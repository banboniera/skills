import os
from enum import StrEnum


class Env(StrEnum):
    DEVELOPMENT = 'development'
    PRODUCTION = 'production'


def app_env() -> Env:
    return Env(os.environ['APP_ENV'])


def permit_verbose_errors() -> bool:
    return app_env() == Env.DEVELOPMENT
