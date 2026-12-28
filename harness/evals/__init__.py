"""Evaluation case formats and validators (no human annotation)."""


def check_names(only, known):
    """Refuse names to run that do not exist: "L01,L02" for "L01 L02" would run nothing, and nothing fails nothing."""
    known = list(dict.fromkeys(known))
    if unknown := [name for name in only or () if name not in known]:
        raise ValueError(
            f"nothing is called {', '.join(map(repr, unknown))}; known, with spaces between: {' '.join(known)}"
        )
