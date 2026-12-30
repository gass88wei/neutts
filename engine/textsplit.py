"""Split text into synthesis-safe pieces, each well under NeuTTS Mini 1's 30 s limit."""
import re

_CJK_LANGS = {"zh", "ja", "ko"}
# Split after sentence-ending punctuation, and after a Latin full stop followed by whitespace.
_SENTENCE = re.compile(r"(?<=[。！？!?；;\n])|(?<=\.)(?=\s)")
# Soft split points: after commas and around whitespace.
_SOFT = re.compile(r"(?<=[，,、：:])|(?<=\s)")
_CJK_CHAR_LIMIT = 36
_LATIN_CHAR_LIMIT = 150


def split_text(text, language):
    """Return non-empty pieces of `text` whose length is capped for the language."""
    base = (language or "en").split("-")[0].lower()
    limit = _CJK_CHAR_LIMIT if base in _CJK_LANGS else _LATIN_CHAR_LIMIT
    pieces = []
    for sentence in _SENTENCE.split(text):
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) <= limit:
            pieces.append(sentence)
            continue
        current = ""
        for part in _SOFT.split(sentence):
            if not part:
                continue
            if len(part) > limit:
                if current:
                    pieces.append(current)
                    current = ""
                for i in range(0, len(part), limit):
                    pieces.append(part[i:i + limit])
            elif len(current) + len(part) <= limit:
                current += part
            else:
                pieces.append(current)
                current = part
        if current:
            pieces.append(current)
    return [p.strip() for p in pieces if p.strip()]
