"""Read shapes from text."""

from shapes import geometry
from shapes.geometry import Shape


def parse(lines, strict=False):
    """Parse lines of numbers."""

    def convert(text):
        try:
            return int(text)
        except ValueError:
            return 0 if not strict else -1

    result = [convert(line) for line in lines if line]
    if strict:
        result.sort(key=lambda v: -v if v else 0)
    return result


class Reader:
    """Readers of shape files."""

    class Inner:
        """The reader that does the work."""

        async def read_all(self, source):
            """Read every record from source."""
            count = 0
            async for record in source:
                match record:
                    case {"kind": "circle"}:
                        count += 1
                    case {"kind": "square"} | {"kind": "rect"}:
                        count += 4
                    case _:
                        pass
            return count


def make(name):
    """Make a shape."""
    return Shape(name), geometry.area(1)
