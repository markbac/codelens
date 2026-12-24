"""Geometry helpers."""

import math

SIDES = 4


def area(radius):
    """Area of a circle."""
    return math.pi * radius ** 2


def classify(width, height):
    """Name the shape of a rectangle."""
    if width <= 0 or height <= 0:
        return "invalid"
    elif width == height:
        return "square"
    for side in (width, height):
        if side > 100:
            return "large"
    return "rectangle"


class Shape:
    """A shape with a name."""

    def __init__(self, name, sides=SIDES):
        """Create a shape."""
        self.name = name
        self.sides = sides

    def _scale(self, factor):
        if factor:
            self.sides *= factor
        return self

    def __repr__(self):
        return f"Shape({self.name!r})"

    def describe(self):
        return f"{self.name} has {self.sides} sides"
