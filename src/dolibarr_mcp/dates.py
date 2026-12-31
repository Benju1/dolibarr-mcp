"""Date conversion shared by the document tools."""

from datetime import date, datetime, timezone


def date_to_timestamp(value: str) -> int:
    """Turn a YYYY-MM-DD date into the Unix timestamp Dolibarr expects.

    Dolibarr adds days to the date in PHP (end of validity of a proposal, due
    date of an invoice). In a date string PHP only counts the leading year, so
    the result lands in January 1970. Noon UTC keeps the calendar day in every
    time zone Dolibarr may render it in.
    """
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError) as e:
        raise ValueError(f"Invalid date '{value}', expected YYYY-MM-DD") from e
    return int(datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc).timestamp())
