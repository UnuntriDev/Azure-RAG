"""Schema the model must fill when analysing a document (OpenAI structured outputs).

The field descriptions are part of the prompt.
"""

from pydantic import BaseModel, Field


class Entity(BaseModel):
    name: str = Field(description="Nazwa encji")
    type: str = Field(description="Typ encji: osoba, organizacja, miejsce, produkt lub inne")


class DocumentAnalysis(BaseModel):
    summary: str = Field(description="Zwięzłe streszczenie dokumentu w 2–3 zdaniach")
    key_points: list[str] = Field(description="3–6 najważniejszych punktów lub wniosków")
    entities: list[Entity] = Field(description="Kluczowe encje wymienione w dokumencie")
    suggested_questions: list[str] = Field(
        description="3 pytania, które użytkownik mógłby zadać o ten dokument"
    )
