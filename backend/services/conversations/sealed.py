"""A stored message that has not been read yet."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic_ai import ModelMessage

from core.vault import Vault

from .projection import MESSAGE


@dataclass(frozen=True, slots=True)
class SealedMessage:
    """A message's stored blob. It holds the vault and never the key, so it opens only while
    the vault is unlocked."""

    blob: str
    vault: Vault

    def open(self) -> ModelMessage:
        return MESSAGE.validate_json(self.vault.decrypt_str(self.blob))
