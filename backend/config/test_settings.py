"""Safe Django settings for the pytest test runner.

This module keeps test-only defaults out of production settings while allowing
pytest-django to initialize the Django application registry during collection.
"""
import os

os.environ.setdefault("DEBUG", "True")
os.environ.setdefault("SECRET_KEY", "pwms-pytest-only-secret-key-not-for-production")

from .settings import *  # noqa: F403,E402

DEBUG = True
SECRET_KEY = os.environ.get(
    "SECRET_KEY",
    "pwms-pytest-only-secret-key-not-for-production",
)
