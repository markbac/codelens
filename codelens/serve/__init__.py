"""`codelens serve`: a local web page for running codelens and reading its results."""

from codelens.serve.server import find_configs, serve

__all__ = ["find_configs", "serve"]
