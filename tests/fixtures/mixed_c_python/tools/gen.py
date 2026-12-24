"""Code generator used as a mixed C + Python fixture."""


def init(count):
    """Start the generator."""
    total = 0
    for i in range(count):
        if i % 2:
            total += i
    return total


def main():
    """Run the generator."""
    return init(3)
