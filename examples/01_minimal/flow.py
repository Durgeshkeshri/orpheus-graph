"""The smallest useful flow: ask one question, branch on the answer, end the call."""

import orpheus_graph as orp
from orpheus_graph import Ask, Constant, Finish, Int, Say


class Minimal(orp.Flow):
    party_size = Int(min=1, max=40)
    max_party = Constant(8)

    ask_size = Ask("How many people is it for?", slot=party_size)
    large_group = Say("I'll pass you to our events team.", wait=True)
    confirmed = Say("You're booked. Goodbye.", wait=True)
    end = Finish()

    ask_size.go(large_group, when=party_size > max_party, end_reason="too_large")
    ask_size.go(confirmed, when=party_size <= max_party, end_reason="completed")
    large_group >> end
    confirmed >> end
