from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field, TypeAdapter


class InsertContent(BaseModel):
    op: Literal["insert_content"] = "insert_content"
    text: str
    locked: list[tuple[int, int]] = []


class InsertFormat(BaseModel):
    op: Literal["insert_format"] = "insert_format"
    text: Literal["\n", "\n\n"]


class DeleteLastWord(BaseModel):
    op: Literal["delete_last_word"] = "delete_last_word"


class DeleteLastLine(BaseModel):
    op: Literal["delete_last_line"] = "delete_last_line"


class DeleteLastSentence(BaseModel):
    op: Literal["delete_last_sentence"] = "delete_last_sentence"


class Replace(BaseModel):
    op: Literal["replace"] = "replace"
    anchor: str
    replacement: str


class RemoveLastUtterance(BaseModel):
    """'scratch that' — drop the most recently dictated utterance."""
    op: Literal["remove_last_utterance"] = "remove_last_utterance"


class Undo(BaseModel):
    op: Literal["undo"] = "undo"


Op = Annotated[
    Union[InsertContent, InsertFormat, DeleteLastWord, DeleteLastLine, DeleteLastSentence,
          Replace, RemoveLastUtterance, Undo],
    Field(discriminator="op"),
]
OpList = TypeAdapter(list[Op])
