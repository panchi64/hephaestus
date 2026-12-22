from icalendar.timezone.zoneinfo import ZONEINFO

class TZP:
    def use(self, provider: str | ZONEINFO) -> None: ...

tzp: TZP
