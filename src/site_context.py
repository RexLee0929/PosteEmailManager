import os
from contextlib import contextmanager
from contextvars import ContextVar

current_site = ContextVar('current_site', default='default')


@contextmanager
def using_site(site):
    token = current_site.set(site)
    try:
        yield
    finally:
        current_site.reset(token)


def site_env(name, default=''):
    site = current_site.get()
    return os.getenv(name if site == 'default' else f'{name}_{site}', default)
