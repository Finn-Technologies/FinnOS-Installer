"""Widths of the parts in the disk bar."""

GAP = 4
MINIMUM = 8
LABEL_WIDTH = 100
HEIGHT = 64


def widths(sizes: list[int], width: float) -> list[float]:
    """Share `width` in proportion to `sizes`, with a gap between parts and none narrower than MINIMUM."""
    room = width - GAP * (len(sizes) - 1)
    result = [0.0] * len(sizes)
    left = dict(enumerate(sizes))
    while left:
        total = sum(left.values())
        narrow = [index for index, size in left.items() if total == 0 or room * size / total < MINIMUM]
        if not narrow:
            for index, size in left.items():
                result[index] = room * size / total
            break
        for index in narrow:
            result[index] = MINIMUM
            room -= MINIMUM
            del left[index]
    return result
