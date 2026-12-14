"""Security utilities: password hashing, JWT operations, and API key management."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple
import jwt
from passlib.context import CryptContext

from app.config import settings

# Password hashing configuration (bcrypt)
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def get_password_hash(password: str) -> str:
    """Hash plaintext password with bcrypt."""
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify plaintext password against bcrypt hash."""
    return pwd_context.verify(plain_password, hashed_password)


def create_access_token(
    data: Dict[str, Any],
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Create a signed JWT access token."""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(
            minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
        )

    to_encode.update({"exp": expire, "iat": datetime.now(timezone.utc)})
    encoded_jwt = jwt.encode(
        to_encode,
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    return encoded_jwt


def decode_access_token(token: str) -> Dict[str, Any]:
    """Decode and cryptographically verify a JWT access token."""
    return jwt.decode(
        token,
        settings.SECRET_KEY,
        algorithms=[settings.ALGORITHM],
    )


def hash_api_key(raw_key: str) -> str:
    """Compute SHA-256 hex digest of raw API key for storage & lookup."""
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


def generate_api_key() -> Tuple[str, str, str]:
    """
    Generate a new M2M API key.
    
    Format:
        raw_key: nmd_live_<64-hex-random>
        prefix:  nmd_live_<8-hex>
        hash:    sha256(raw_key)

    Returns:
        tuple of (raw_key, prefix, sha256_hash)
    """
    random_hex = secrets.token_hex(32)  # 64 characters
    raw_key = f"nmd_live_{random_hex}"
    prefix = f"nmd_live_{random_hex[:8]}"
    key_hash = hash_api_key(raw_key)
    return raw_key, prefix, key_hash


def role_str(role) -> str:
    """Safely extract the string value from a UserRole enum or a plain string."""
    return role.value if hasattr(role, "value") else str(role)
