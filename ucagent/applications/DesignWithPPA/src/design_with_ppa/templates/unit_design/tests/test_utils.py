"""Deterministic random stimulus shared by reference and RTL tests."""


def get_seed(seed: int) -> int:
    """Use the test's explicit integer seed on every backend and rerun."""
    if type(seed) is not int:
        raise TypeError("Pass a fixed integer seed")
    return seed


def repeat_count() -> int:
    """Run the same number of random trials on both implementations."""
    return 100
