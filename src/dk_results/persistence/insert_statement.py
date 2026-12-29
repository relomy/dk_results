"""The INSERT statement ``dkcontests`` prints for the contest it matched."""


def print_sql_insert(contest):
    def _sql_literal(value):
        if value is None:
            return "NULL"
        if isinstance(value, bool):
            return str(int(value))
        if isinstance(value, (int, float)):
            return str(value)
        text = str(value).replace("'", "''")
        return f"'{text}'"

    fields = [
        "sport",
        "dk_id",
        "name",
        "start_date",
        "draft_group",
        "total_prizes",
        "entries",
        "positions_paid",
        "entry_fee",
        "entry_count",
        "max_entry_count",
    ]
    values = [
        contest.sport,
        contest.id,
        contest.name,
        contest.start_dt,
        contest.draft_group,
        contest.total_prizes,
        contest.entries,
        None,
        contest.entry_fee,
        contest.entry_count,
        contest.max_entry_count,
    ]
    value_str = ", ".join(_sql_literal(v) for v in values)
    print(f"INSERT INTO contests ({', '.join(fields)}) VALUES ({value_str})")
