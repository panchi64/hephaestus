"""The routines' prompts: reading a schedule phrase ("every weekday at 9") into a schedule,
and the built-in routines' own."""

ROUTINE_SCHEDULE_INSTRUCTIONS = (
    "You turn a short phrase into a schedule for a recurring job. You are given the current "
    "date and time and the operator's time zone.\n"
    "\n"
    "Pick exactly one type. 'once' for a single moment: write run_at as local wall-clock "
    "time in the operator's zone, with no offset, choosing the next such moment in the "
    "future. 'interval' for a fixed period with no particular clock time (every 15 "
    "minutes, every 2 hours): write every_minutes. 'cron' for anything tied to clock time "
    "or calendar days (every weekday at 9, the first of the month): write a standard "
    "five-field cron expression in the operator's local time.\n"
    "\n"
    "Invent nothing. Leave the fields the chosen type does not use empty."
)

#: The built-in routine that keeps ``~/memory`` tidy.
MEMORY_TIDY_PROMPT = (
    "Tidy the operator's memory in `~/memory`. Read `MEMORY.md` and every memory file. "
    "Merge files that cover the same subject into one, keeping the clearest wording and "
    "every distinct fact, and pin the merged file if any of its sources was pinned. "
    "Correct a memory that a later one, or a recent conversation in `~/sessions`, shows is "
    "out of date, and delete one the operator took back. Keep each file's one-line "
    "`description` accurate, and bring `MEMORY.md` in line, one line per file. Leave a "
    "memory you are unsure about as it is.\n"
    "\n"
    "End with a short list of what you merged, corrected or deleted, or say the memory "
    "was already tidy."
)
