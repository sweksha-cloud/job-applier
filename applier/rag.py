"""Search over your own notes, so written answers come from things you really did."""
import json
import math
import re
from collections import Counter
from pathlib import Path

WORD = re.compile(r"[a-z0-9][a-z0-9+#.]*[a-z0-9+#]|[a-z0-9]")
STOP = set("a an and are as at be been but by did do for from had has have how i in is it its me my of on or our so that the "
           "their them they this to us was we were what when which who why will with you your tell describe time".split())
SECRET = re.compile(r"(?i)(api[_-]?key|secret|password|token)\s*[=:]\s*\S{8,}|-----BEGIN|sk-[a-z0-9-]{16,}|mongodb(\+srv)?://\S+:\S+@|postgres(ql)?://\S+:\S+@")


def words(text):
    out = []
    for word in WORD.findall(text.lower()):
        if word in STOP:
            continue
        # light stemming so "deploys", "deployed" and "deploying" match
        for ending in ("ing", "ed", "es", "s"):
            if word.endswith(ending) and len(word) - len(ending) >= 4:
                word = word[: -len(ending)]
                break
        out.append(word)
    return out


def split_notes(name, text, size=1100):
    """Split on headings, then paragraphs. Each piece keeps its heading path so it makes sense alone."""
    chunks, path, block = [], [], []

    def flush():
        body = "\n".join(block).strip()
        block.clear()
        if len(body) < 40:
            return
        piece = ""
        for part in re.split(r"\n\s*\n", body):
            if piece and len(piece) + len(part) > size:
                chunks.append((" > ".join(path), piece.strip()))
                piece = ""
            piece += part + "\n\n"
        if piece.strip():
            chunks.append((" > ".join(path), piece.strip()))

    for line in text.splitlines():
        heading = re.match(r"(#{1,5})\s+(.*)", line)
        if heading:
            flush()
            del path[len(heading.group(1)) - 1:]
            path.append(heading.group(2).strip())
        elif not SECRET.search(line):
            block.append(line)
    flush()
    return [{"id": f"{name}#{i}", "heading": h, "text": t} for i, (h, t) in enumerate(chunks)]


class Notes:
    def __init__(self, chunks, vectors=None, embed=None):
        self.chunks = chunks
        self.vectors, self.embed = vectors, embed
        self.counts = [Counter(words(c["id"] + " " + c["heading"] + " " + c["text"])) for c in chunks]
        self.lengths = [sum(c.values()) for c in self.counts]
        self.average = sum(self.lengths) / max(1, len(chunks))
        self.seen_in = Counter(word for count in self.counts for word in count)

    def headings(self):
        return list(dict.fromkeys(c["heading"] for c in self.chunks))

    def _keyword_order(self, query):
        scores = [0.0] * len(self.chunks)
        for word in set(words(query)):
            if word not in self.seen_in:
                continue
            rarity = math.log(1 + (len(self.chunks) - self.seen_in[word] + 0.5) / (self.seen_in[word] + 0.5))
            for i, count in enumerate(self.counts):
                if word in count:
                    tf = count[word]
                    scores[i] += rarity * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * self.lengths[i] / self.average))
        return [i for i in sorted(range(len(scores)), key=lambda i: -scores[i]) if scores[i] > 0]

    def _meaning_order(self, query):
        vector = self.embed([query])[0]
        scores = [sum(a * b for a, b in zip(vector, v, strict=True)) for v in self.vectors]
        return sorted(range(len(scores)), key=lambda i: -scores[i])

    def search(self, queries, k=8):
        """Merge the rankings of every query (reciprocal rank fusion)."""
        merged = Counter()
        for query in [queries] if isinstance(queries, str) else queries:
            orders = [self._keyword_order(query)]
            if self.vectors:
                orders.append(self._meaning_order(query))
            for order in orders:
                for rank, i in enumerate(order[:40]):
                    merged[i] += 1 / (60 + rank)
        return [self.chunks[i] for i, _ in merged.most_common(k)]


def embedder():
    from fastembed import TextEmbedding
    model = TextEmbedding("BAAI/bge-small-en-v1.5")
    return lambda texts: [v.tolist() for v in model.embed(texts, batch_size=16)]


def build(files, out, use_embeddings=False):
    chunks = []
    for path in files:
        name = "/".join(Path(path).parts[-3:])
        chunks += split_notes(name, Path(path).read_text(errors="replace"))
    vectors = embedder()([c["heading"] + "\n" + c["text"] for c in chunks]) if use_embeddings and chunks else None
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"chunks": chunks, "vectors": vectors}))
    return Notes(chunks, vectors, embedder() if vectors else None)


def load(path):
    if not path.exists():
        return Notes([])
    data = json.loads(path.read_text())
    return Notes(data["chunks"], data["vectors"], embedder() if data["vectors"] else None)
