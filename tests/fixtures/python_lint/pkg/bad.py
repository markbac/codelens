"""Known violations for the ruff and pylint tests."""
import os


def f(a=[]):
    x = 1
    return eval("a")


def g():
    return "this line is longer than one hundred characters so E501 would fire if line length were on"
