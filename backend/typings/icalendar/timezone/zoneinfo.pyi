from datetime import tzinfo

from icalendar import Timezone

class ZONEINFO:
    def __init__(self) -> None: ...
    def create_timezone(self, tz: Timezone) -> tzinfo: ...
