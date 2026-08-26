"""Test-name normalization via SapBERT entity-linking embeddings.

SapBERT (cambridgeltl/SapBERT-from-PubMedBERT-fulltext) is self-alignment-pretrained
on UMLS synonym pairs so that name variants of the same biomedical concept (e.g.
"Hb" / "HGB" / "Haemoglobin") land close together in embedding space. This replaces
a hand-maintained alias/synonym table: matching is done by cosine similarity against
the clinic's canonical reference names, not literal NER span-tagging.

**Why the floor is where it is, and why exact matching sits in front of it.** Matching
into a 20-name clinic file is an open-set problem answered by a closed-set argmax: the
reports carry roughly 60 analytes, so every unlisted one is still handed its nearest
listed neighbour. That is not cosmetic -- a wrong match imports another test's reference
range, which is how `VLDL 68 mg/dl` came back "normal" against LDL's 0-100 when its own
printed range is "upto 40".

Measured across the corpus, similarity does separate the two populations, but only well
above the original 0.5 floor: genuine synonyms score at or above 0.812 ("HGB", "Hb"
0.926, "Total WBC Count" 0.952) and wrong matches at or below 0.725 ("LDL/HDL" 0.725,
"HBA1c" -> Hemoglobin 0.651, "VLDL" 0.615). `NAME_MATCH_FLOOR` sits in that gap.

Some correct matches score below it anyway, because the report punctuates the name
("M.C.V.", "R.B.C. COUNT"). Those are recovered by comparing names with punctuation and
case stripped -- deterministic, and cheaper than weakening the floor for everything. What
does not clear either test is reported unmatched, and [flagging](flagging.py) falls back
to the range printed on the report, so an unmatched name still yields a usable flag.
"""

import re

import torch
from transformers import AutoModel, AutoTokenizer

from app.config import NAME_MATCH_FLOOR, NAME_MATCH_MODEL

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _normalize(name: str) -> str:
    """Collapses punctuation and case so printed abbreviations meet canonical spellings."""
    return _NON_ALNUM_RE.sub("", name.strip().lower())


def _cls_embed(texts: list[str], tokenizer, model) -> torch.Tensor:
    tokens = tokenizer(texts, padding=True, truncation=True, max_length=64, return_tensors="pt")
    with torch.no_grad():
        output = model(**tokens)
    cls_embeddings = output.last_hidden_state[:, 0, :]
    return torch.nn.functional.normalize(cls_embeddings, p=2, dim=1)


class NameMatcher:
    def __init__(self, canonical_names: list[str], model_name: str = NAME_MATCH_MODEL):
        self.tokenizer = AutoTokenizer.from_pretrained(model_name)
        self.model = AutoModel.from_pretrained(model_name)
        self.model.eval()

        self.canonical_names = canonical_names
        self.canonical_embeddings = _cls_embed(canonical_names, self.tokenizer, self.model)
        self._by_normalized = {_normalize(name): name for name in canonical_names}

    def match(self, raw_name: str) -> tuple[str | None, float]:
        """Returns (matched_canonical_name, confidence). matched_canonical_name is None
        when the name neither matches a canonical name exactly (ignoring punctuation and
        case) nor clears NAME_MATCH_FLOOR."""
        exact = self._by_normalized.get(_normalize(raw_name))
        if exact is not None:
            return exact, 1.0

        query_embedding = _cls_embed([raw_name], self.tokenizer, self.model)
        similarities = (query_embedding @ self.canonical_embeddings.T).squeeze(0)
        best_idx = int(torch.argmax(similarities).item())
        best_score = float(similarities[best_idx].item())

        if best_score < NAME_MATCH_FLOOR:
            return None, best_score
        return self.canonical_names[best_idx], best_score
