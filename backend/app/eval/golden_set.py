"""Golden eval set: questions with ground-truth answers for the demo corpus.

The answers come from polska-fakty.pdf, which has to be uploaded and indexed first. The file is
not part of this repository.
"""

from pydantic import BaseModel


class GoldenQuestion(BaseModel):
    question: str
    ground_truth: str


GOLDEN: list[GoldenQuestion] = [
    GoldenQuestion(
        question="Jaka jest stolica Polski?",
        ground_truth="Stolicą Polski jest Warszawa.",
    ),
    GoldenQuestion(
        question="Jaki jest najwyższy szczyt Polski i ile ma metrów?",
        ground_truth="Najwyższym szczytem Polski są Rysy w Tatrach, 2499 m n.p.m.",
    ),
    GoldenQuestion(
        question="Nad jaką rzeką leży Warszawa?",
        ground_truth="Warszawa leży nad Wisłą.",
    ),
    GoldenQuestion(
        question="W jakich górach leży najwyższy szczyt Polski?",
        ground_truth="Najwyższy szczyt Polski, Rysy, leży w Tatrach.",
    ),
]
