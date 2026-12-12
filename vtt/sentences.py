"""Reference sentences for the speech-accuracy check (original text)."""

SENTENCES: list[str] = [
    "Please remind me to buy milk and eggs on the way home tomorrow.",
    "The kettle is on, so could you bring the mugs to the kitchen table?",
    "I left my keys in the blue jacket hanging by the front door.",
    "Can we move the team meeting to Thursday afternoon instead of Monday?",
    "The train to the airport leaves at quarter past six in the morning.",
    "We rode the Mae Hong Son loop through seven hundred curves before lunch.",
    "The fuel stop in the mountain village was closed, so we pushed on.",
    "Rain rolled in over the ridge just as we reached the high pass.",
    "Ask the guesthouse owner whether the ferry runs on Sunday mornings.",
    "After the river crossing the road turned to gravel for another forty kilometres.",
]


def sentence(i: int) -> str:
    """Return the reference sentence at index i, wrapping modulo the list length."""
    return SENTENCES[i % len(SENTENCES)]
