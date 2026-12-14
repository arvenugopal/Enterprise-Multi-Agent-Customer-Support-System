"""Sign-in and role-based access: customer, reviewer and admin.

Passwords are hashed with scrypt from the standard library. Sessions are short-lived
HS256 JWTs. Every request re-reads the user, so a disabled account stops working at once.
"""
import hashlib, hmac, logging, os, secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings

ROLES = ('customer', 'reviewer', 'admin')
STAFF = ('reviewer', 'admin')
_bearer = HTTPBearer(auto_error=False)
log = logging.getLogger(__name__)


def hash_password(password):
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f'scrypt${salt.hex()}${digest.hex()}'


def verify_password(password, stored):
    try:
        scheme, salt, digest = stored.split('$')
    except (ValueError, AttributeError):
        return False
    if scheme != 'scrypt':
        return False
    check = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(check.hex(), digest)


# Used to spend the same time on unknown emails as on wrong passwords.
_DUMMY_HASH = hash_password(secrets.token_hex(8))


@lru_cache(maxsize=1)
def jwt_secret():
    if settings.jwt_secret:
        return settings.jwt_secret
    if settings.local_mode:
        log.warning('JWT_SECRET not set; using a random secret for this process (local mode only).')
        return secrets.token_urlsafe(32)
    raise RuntimeError('JWT_SECRET is required when LOCAL_MODE is false')


def issue_token(user):
    now = datetime.now(timezone.utc)
    claims = {'sub': user['email'], 'role': user['role'], 'iat': now,
              'exp': now + timedelta(minutes=settings.jwt_ttl_minutes)}
    return jwt.encode(claims, jwt_secret(), algorithm='HS256')


def authenticate(email, password):
    from app.db import get_user
    user = get_user(email.strip().lower())
    if not user or not user['active']:
        verify_password(password, _DUMMY_HASH)
        return None
    return user if verify_password(password, user['password_hash']) else None


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)):
    from app.db import get_user
    if creds is None or creds.scheme.lower() != 'bearer':
        raise HTTPException(401, 'Sign in required', headers={'WWW-Authenticate': 'Bearer'})
    try:
        claims = jwt.decode(creds.credentials, jwt_secret(), algorithms=['HS256'], options={'require': ['exp', 'sub']})
    except jwt.PyJWTError:
        raise HTTPException(401, 'Invalid or expired session', headers={'WWW-Authenticate': 'Bearer'}) from None
    user = get_user(claims['sub'])
    if not user or not user['active']:
        raise HTTPException(401, 'Account not active', headers={'WWW-Authenticate': 'Bearer'})
    return public(user)


def require_role(*roles):
    def check(user=Depends(current_user)):
        if user['role'] not in roles:
            from app import audit
            audit.record('access.denied', 'wrong_role', user['email'], user['role'], None, {'needs': list(roles)})
            raise HTTPException(403, 'Not allowed for your role')
        return user
    return check


def is_staff(user):
    return user['role'] in STAFF


def public(user):
    return {'email': user['email'], 'role': user['role'], 'customer': user.get('customer'),
            'active': user.get('active', True)}


DEMO_USERS = [('admin@example.com', 'admin', None), ('reviewer@example.com', 'reviewer', None)] + \
    [(f'customer{i}@example.com', 'customer', f'Customer {i}') for i in range(1, 11)]


def seed_users():
    """Create demo accounts (local mode by default) and the optional bootstrap admin."""
    from app.db import create_user
    seed = settings.local_mode if settings.seed_demo_users is None else settings.seed_demo_users
    if seed:
        for email, role, customer in DEMO_USERS:
            create_user(email, hash_password(settings.demo_password), role, customer, exist_ok=True)
    if settings.bootstrap_admin_email and settings.bootstrap_admin_password:
        create_user(settings.bootstrap_admin_email.lower(), hash_password(settings.bootstrap_admin_password),
                    'admin', None, exist_ok=True)
