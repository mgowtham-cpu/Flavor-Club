from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form, Header, WebSocket, WebSocketDisconnect
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from sqlmodel import SQLModel, Session, create_engine, select, or_, and_
from typing import Optional, List
from datetime import datetime, timedelta
from passlib.context import CryptContext
from pydantic import BaseModel
import jwt
import os
import json

# IMPORT YOUR MODELS
from models import User, Post, Message, PostLike 

# --- Configuration ---
SECRET = "FLAVOR_CLUB_SECRET_KEY" 
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
app = FastAPI(title="Flavor Club")

# --- Database Setup ---
engine = create_engine("sqlite:///./food_forum.db", connect_args={"check_same_thread": False})
SQLModel.metadata.create_all(engine)

def get_session():
    with Session(engine) as session:
        yield session

def create_access_token(data: dict):
    to_encode = data.copy()
    to_encode.update({"exp": datetime.utcnow() + timedelta(minutes=1440)})
    return jwt.encode(to_encode, SECRET, algorithm="HS256")

if not os.path.exists("uploads"):
    os.makedirs("uploads")

# --- WebSocket Connection Manager ---
class ConnectionManager:
    def __init__(self):
        self.active_connections: dict[str, WebSocket] = {}

    async def connect(self, username: str, websocket: WebSocket):
        await websocket.accept()
        self.active_connections[username] = websocket

    def disconnect(self, username: str):
        if username in self.active_connections:
            del self.active_connections[username]

    async def send_private_message(self, message: dict, receiver: str):
        if receiver in self.active_connections:
            await self.active_connections[receiver].send_json(message)

manager = ConnectionManager()

# --- AUTH API ---
class UserCreate(BaseModel):
    username: str
    email: str
    password: str

@app.post("/auth/register")
def register(user_data: UserCreate, session: Session = Depends(get_session)):
    if session.exec(select(User).where(User.email == user_data.email)).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    hashed = pwd_context.hash(user_data.password)
    new_user = User(username=user_data.username, email=user_data.email, password_hash=hashed)
    session.add(new_user)
    session.commit()
    session.refresh(new_user)
    token = create_access_token({"sub": new_user.email, "sub_name": new_user.username})
    return {"access_token": token, "user": {"username": new_user.username}}

@app.post("/auth/login")
def login(form_data: OAuth2PasswordRequestForm = Depends(), session: Session = Depends(get_session)):
    user = session.exec(select(User).where(User.email == form_data.username)).first()
    if not user or not pwd_context.verify(form_data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    token = create_access_token({"sub": user.email, "sub_name": user.username})
    return {"access_token": token, "user": {"username": user.username}}

# --- POSTS API ---
@app.get("/posts")
def get_posts(authorization: Optional[str] = Header(None), session: Session = Depends(get_session)):
    statement = select(Post, User.username).join(User)
    results = session.exec(statement).all()
    
    current_user_id = None
    if authorization:
        try:
            token = authorization.split(" ")[-1]
            payload = jwt.decode(token, SECRET, algorithms=["HS256"])
            user = session.exec(select(User).where(User.email == payload["sub"])).first()
            if user: current_user_id = user.id
        except:
            pass

    posts_list = []
    for p, u in results:
        has_liked = False
        if current_user_id:
            like = session.exec(select(PostLike).where(PostLike.user_id == current_user_id, PostLike.post_id == p.id)).first()
            has_liked = True if like else False
            
        posts_list.append({
            "id": p.id, 
            "title": p.title, 
            "body": p.body, 
            "image_url": p.image_url, 
            "likes": p.likes, 
            "username": u,
            "has_liked": has_liked
        })
    return posts_list

@app.post("/posts")
async def create_post(
    title: str = Form(...),
    body: str = Form(...),
    image: Optional[UploadFile] = File(None),
    authorization: str = Header(...),
    session: Session = Depends(get_session)
):
    try:
        token = authorization.split(" ")[-1]
        payload = jwt.decode(token, SECRET, algorithms=["HS256"])
        email = payload["sub"]
        user = session.exec(select(User).where(User.email == email)).one()
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid session")

    img_url = None
    if image:
        file_path = f"uploads/{image.filename}"
        with open(file_path, "wb") as f:
            f.write(await image.read())
        img_url = f"/{file_path}"
    
    new_post = Post(title=title, body=body, image_url=img_url, author_id=user.id)
    session.add(new_post)
    session.commit()
    return {"message": "Success"}

# --- UNLIKE & LIKE FEATURE (TOGGLE) ---
@app.post("/posts/{post_id}/like")
def toggle_like(post_id: int, authorization: str = Header(...), session: Session = Depends(get_session)):
    try:
        token = authorization.split(" ")[-1]
        payload = jwt.decode(token, SECRET, algorithms=["HS256"])
        user = session.exec(select(User).where(User.email == payload["sub"])).one()
    except Exception:
        raise HTTPException(status_code=401, detail="Login required")

    post = session.get(Post, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    existing_like = session.exec(
        select(PostLike).where(PostLike.user_id == user.id, PostLike.post_id == post_id)
    ).first()

    if existing_like:
        # UNLIKE LOGIC: Remove from PostLike table, decrease count
        session.delete(existing_like)
        post.likes = max(0, post.likes - 1)
        status = "unliked"
    else:
        # LIKE LOGIC: Add to PostLike table, increase count
        new_like = PostLike(user_id=user.id, post_id=post_id)
        session.add(new_like)
        post.likes += 1
        status = "liked"

    session.add(post)
    session.commit()
    session.refresh(post)
    return {"likes": post.likes, "status": status}

# --- DELETE FEATURES ---

@app.delete("/posts/{post_id}")
def delete_post(post_id: int, authorization: str = Header(...), session: Session = Depends(get_session)):
    try:
        token = authorization.split(" ")[-1]
        payload = jwt.decode(token, SECRET, algorithms=["HS256"])
        user = session.exec(select(User).where(User.email == payload["sub"])).one()
        
        post = session.get(Post, post_id)
        if not post:
            raise HTTPException(status_code=404, detail="Post not found")
        if post.author_id != user.id:
            raise HTTPException(status_code=403, detail="Not authorized")
        
        session.delete(post)
        session.commit()
        return {"status": "deleted"}
    except Exception:
        raise HTTPException(status_code=401, detail="Authentication failed")

@app.delete("/users/me")
def delete_account(authorization: str = Header(...), session: Session = Depends(get_session)):
    try:
        token = authorization.split(" ")[-1]
        payload = jwt.decode(token, SECRET, algorithms=["HS256"])
        user = session.exec(select(User).where(User.email == payload["sub"])).one()
        
        # This will delete the user. 
        # Note: If cascade is set in models, it deletes all their posts too.
        session.delete(user)
        session.commit()
        return {"status": "account deleted"}
    except Exception:
        raise HTTPException(status_code=401, detail="Authentication failed")

# --- CHAT & WEBSOCKETS (REMAIN UNCHANGED) ---

@app.get("/users")
def get_all_users(session: Session = Depends(get_session)):
    return session.exec(select(User.username)).all()

@app.get("/messages/{user1}/{user2}")
def get_chat_history(user1: str, user2: str, session: Session = Depends(get_session)):
    statement = select(Message).where(
        or_(
            and_(Message.sender_username == user1, Message.receiver_username == user2),
            and_(Message.sender_username == user2, Message.receiver_username == user1)
        )
    ).order_by(Message.timestamp)
    return session.exec(statement).all()

@app.websocket("/ws/{username}")
async def websocket_endpoint(websocket: WebSocket, username: str):
    await manager.connect(username, websocket)
    try:
        while True:
            data = await websocket.receive_text()
            msg_json = json.loads(data)
            with Session(engine) as session:
                new_msg = Message(sender_username=username, receiver_username=msg_json["to"], content=msg_json["content"])
                session.add(new_msg)
                session.commit()
            await manager.send_private_message({"sender": username, "content": msg_json["content"]}, msg_json["to"])
    except WebSocketDisconnect:
        manager.disconnect(username)

# --- UI ROUTES ---@app.put("/posts/{post_id}")
async def update_post(
    post_id: int,
    title: str = Form(...),
    body: str = Form(...),
    image: Optional[UploadFile] = File(None),
    authorization: str = Header(...),
    session: Session = Depends(get_session)
):
    # 1. Authenticate the user
    try:
        token = authorization.split(" ")[-1]
        payload = jwt.decode(token, SECRET, algorithms=["HS256"])
        email = payload["sub"]
        user = session.exec(select(User).where(User.email == email)).one()
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid session")

    # 2. Find the existing post
    post = session.get(Post, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    
    # 3. Check ownership (Don't let users edit other people's posts!)
    if post.author_id != user.id:
        raise HTTPException(status_code=403, detail="Not authorized to edit this post")

    # 4. Update the fields
    post.title = title
    post.body = body

    # 5. Handle new image if provided
    if image:
        file_path = f"uploads/{image.filename}"
        with open(file_path, "wb") as f:
            f.write(await image.read())
        post.image_url = f"/{file_path}"
    
    session.add(post)
    session.commit()
    session.refresh(post)
    return {"message": "Update successful", "post_id": post_id}
@app.get("/")
def read_index(): return FileResponse("static/index.html")
@app.get("/login")
def read_login(): return FileResponse("static/login.html")
@app.get("/register")
def read_register(): return FileResponse("static/register.html")
@app.get("/upload")
def read_upload(): return FileResponse("static/Upload.html")
@app.get("/profile")
def read_profile(): return FileResponse("static/profile.html")
@app.get("/chat")
def read_chat(): return FileResponse("static/chat.html")

app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")