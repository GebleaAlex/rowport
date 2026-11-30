"""Write the example schema and a deliberately messy file to import against it.

    python examples/make_samples.py

The mess is the kind real exports have: a title above the header, decimal commas, three spellings
of a country, an impossible date, a few missing or repeated e-mail addresses.
"""

from __future__ import annotations

import datetime as dt
import random
from pathlib import Path

from rowport import Choice, Field, Rule, Schema

HERE = Path(__file__).parent

SCHEMA = Schema(
    name="customers",
    fields=[
        Field("name", label="Full name", required=True, example="Ana Pop"),
        Field("email", label="E-mail", type="email", required=True, unique=True, aliases=("mail",)),
        Field(
            "country",
            label="Country",
            type="choice",
            choices=(
                Choice("RO", label="Romania", aliases=("România",)),
                Choice("DE", label="Germany", aliases=("Deutschland",)),
            ),
        ),
        Field("signup", label="Signup date", type="date", example="31/12/2024"),
        Field("amount", label="Amount", type="decimal", scale=2, aliases=("amount ron",)),
        Field("active", label="Active", type="boolean"),
        Field("seats", label="Seats", type="integer", minimum=1, maximum=4),
        Field("end", label="End date", type="date", aliases=("end",)),
    ],
    rules=[Rule("compare", left="end", op=">=", right="signup")],
)

FIRST = ["Ana", "Bob", "Carol", "Dan", "Eva", "Florin", "Gina", "Horia", "Ioana", "Jan", "Karin", "Luca", "Maria"]
LAST = ["Pop", "Stone", "Ionescu", "Marin", "Schmidt", "Dumitru", "Weber", "Stan", "Radu", "Meyer"]
COUNTRIES = (
    ["Romania"] * 40
    + ["Germany"] * 30
    + ["RO"] * 8
    + ["DE"] * 8
    + ["România"] * 5
    + ["Deutschland"] * 3
    + ["Rumania"] * 3
    + ["Germny"] * 2
    + ["France"]
)


def messy_rows(count: int, seed: int = 7) -> list[str]:
    rng = random.Random(seed)
    lines = [
        "Customer export 2024;;;;;;;",
        ";;;;;;;",
        "Full Name;E-mail;Country;Signup Date;Amount (RON);Active;Seats;End",
    ]
    for i in range(count):
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        email = f"{name.lower().replace(' ', '.')}{i}@example.com"
        if i % 97 == 5:
            email = email.replace("@", "")
        if i % 113 == 7:
            email = "ana.pop0@example.com"
        if i % 151 == 9:
            name = ""
        day = dt.date(2023, 1, 1) + dt.timedelta(days=rng.randrange(700))
        signup = day.strftime("%d/%m/%Y") if i % 131 != 11 else "31/02/2024"
        amount = f"{rng.randrange(10, 90000) / 10:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")
        if i % 140 == 13:
            amount = "n/a"
        active = rng.choice(["da", "nu", "yes", "no", "1", "0"]) if i % 170 != 15 else "maybe"
        seats = str(rng.randrange(1, 5)) if i % 60 != 17 else str(rng.randrange(5, 9))
        gap = rng.randrange(-20, -1) if i % 90 == 19 else rng.randrange(1, 400)
        end = (day + dt.timedelta(days=gap)).strftime("%d/%m/%Y") if i % 3 == 0 else ""
        lines.append(";".join([name, email, rng.choice(COUNTRIES), signup, amount, active, seats, end]))
    return lines


def main() -> None:
    (HERE / "customers.schema.json").write_text(SCHEMA.to_json() + "\n", encoding="utf-8", newline="\n")
    (HERE / "customers-messy.csv").write_text("\n".join(messy_rows(1200)) + "\n", encoding="utf-8", newline="\n")
    print("wrote customers.schema.json and customers-messy.csv")


if __name__ == "__main__":
    main()
