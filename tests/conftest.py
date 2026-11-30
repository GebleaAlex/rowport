from __future__ import annotations

import pytest

from rowport import Choice, Field, Rule, Schema

MESSY_CSV = """Customer export;;;;;;;
;;;;;;;
Full Name;E-mail;Country;Signup Date;Amount (RON);Active;Seats;End
Ana Pop;ANA@Example.com;Romania;31/12/2024;1.234,50;da;3;15/01/2025
Bob Stone;bob@example;romania;01/02/2024;12,5;no;2;01/01/2024
;carol@example.com;Germany;2024-03-05;  7 ;yes;x;
Dan Ionescu;dan@example.com;Rumania;25/13/2024;abc;maybe;4;
Eva Marin;ana@example.com;DE;05/06/2024;(100,00);1;5;06/06/2024
"""


@pytest.fixture
def schema() -> Schema:
    return Schema(
        name="customers",
        fields=[
            Field("name", label="Full name", required=True),
            Field("email", type="email", required=True, unique=True, aliases=("e-mail", "mail")),
            Field(
                "country",
                type="choice",
                choices=(
                    Choice("RO", label="Romania", aliases=("România",)),
                    Choice("DE", label="Germany", aliases=("Deutschland",)),
                ),
            ),
            Field("signup", type="date", label="Signup date"),
            Field("amount", type="decimal", label="Amount", aliases=("amount ron",), scale=2),
            Field("active", type="boolean"),
            Field("seats", type="integer", minimum=1, maximum=4),
            Field("end", type="date"),
        ],
        rules=[Rule("compare", left="end", op=">=", right="signup")],
    )


@pytest.fixture
def messy_csv() -> bytes:
    return MESSY_CSV.encode("utf-8")
