from sqlmodel import SQLModel, Field, Relationship
from typing import Optional, List
from datetime import datetime

# 1. PostLike Table
class PostLike(SQLModel, table=True):
    # Added ondelete="CASCADE" to the foreign keys so likes are 
    # automatically removed if the user or post is deleted.
    user_id: int = Field(foreign_key="user.id", ondelete="CASCADE", primary_key=True)
    post_id: int = Field(foreign_key="post.id", ondelete="CASCADE", primary_key=True)

# 2. User Table
class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    email: str = Field(unique=True, index=True)
    password_hash: str
    
    # cascade_delete=True ensures posts are deleted when the user is deleted
    posts: List["Post"] = Relationship(back_populates="author", cascade_delete=True)

# 3. Post Table
class Post(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    body: str
    image_url: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    likes: int = Field(default=0)
    
    # ondelete="CASCADE" tells the database itself to handle the deletion
    author_id: int = Field(foreign_key="user.id", ondelete="CASCADE")
    author: Optional[User] = Relationship(back_populates="posts")

# 4. Message Table
class Message(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    sender_username: str = Field(index=True)
    receiver_username: str = Field(index=True)
    content: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)