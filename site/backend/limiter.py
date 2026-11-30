# backend/limiter.py
"""
Общий rate-limiter (slowapi) для всех роутеров.
Ограничения считаются по IP-адресу клиента.
"""
from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address)
