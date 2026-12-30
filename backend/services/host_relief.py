"""What is done about a computer that is short of memory, beyond running less at once."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from runs.governor import Governor
from services.vm import ConversationMachines

RELIEF_INTERVAL_S = 10.0
#: How long a conversation's VM must have been idle to be deleted early. Its files stay.
IDLE_VM_S = 300.0

_TITLE = "A model is too large for this computer"


class HostRelief:
    def __init__(
        self,
        governor: Governor,
        machines: ConversationMachines | None,
        notify: Callable[[str, str], Awaitable[None]],
    ) -> None:
        self._governor: Governor = governor
        self._machines: ConversationMachines | None = machines
        self._notify: Callable[[str, str], Awaitable[None]] = notify
        self._told: set[str] = set()

    async def step(self) -> None:
        """Give memory back while there is too little, and say so when that can't help."""
        if self._governor.strain != "memory":
            return
        if self._machines is not None:
            await self._machines.sweep(idle_for_s=IDLE_VM_S)
        model = self._governor.too_much_alone
        if model is not None and model not in self._told:
            self._told.add(model)
            await self._notify(
                _TITLE,
                f"{model or 'The local model'} leaves this computer short of memory even with "
                + "nothing else running. A smaller model, or a shorter context window, would "
                + "run better.",
            )
