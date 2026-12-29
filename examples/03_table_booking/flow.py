"""The table-booking flow as a class. ``graph.yaml`` is the same graph in YAML.

The one difference is the name of the party-size question: ``ask_size`` here, because a class
attribute cannot share a name with the ``party_size`` slot.
"""

import orpheus_graph as orp
from orpheus_graph import Ask, Bool, Constant, Date, Finish, Int, Interrupt, Say, Str


class TableBooking(orp.Flow, version="1.0.0"):
    """Phone a guest, confirm who they are, take a party size and a date."""

    # What we collect
    is_right_person = Bool()
    can_talk = Bool()
    party_size = Int(min=1, max=40, rejection_message="Please tell me the number.")
    date = Date()
    callback_time = Str()
    max_party = Constant(8)

    # What the agent says and asks
    greeting = Ask("Hello, am I speaking with {name}?", slot=is_right_person)
    intro = Say("I'm calling about your table booking.")
    ask_size = Ask("How many people is it for?", slot=party_size, optional=[date],
                   retries=2, retry_text="Sorry, how many?", exhausted=orp.Goto("unclear"))
    pick_date = Ask("Which date would you like?", slot=date)
    confirmed = Say("You're booked for {date}. Goodbye.", wait=True)
    wrong_person = Say("Sorry to have troubled you. Goodbye.", wait=True)
    unclear = Say("Let me pass you to a colleague.", wait=True)
    large_group = Say("For a group that size I'll pass you to our events team.", wait=True)
    callback_ask = Ask("When would be a better time to call?", slot=callback_time,
                       tags=["closing"])
    callback_bye = Say("We'll call you {callback_time}. Goodbye.", wait=True, tags=["closing"])
    end = Finish()
    to_staff = Finish("handoff", signals=[orp.Signal("handoff", slots=["party_size", "date"])])

    # Where it goes
    greeting.go(intro, when=is_right_person.is_(True))
    greeting.go(wrong_person, when=is_right_person.is_(False), end_reason="wrong_person")
    intro >> ask_size
    ask_size.go(large_group, when=party_size > max_party, end_reason="too_large_for_phone",
                direct_only=True)
    ask_size.go(pick_date, when=party_size <= max_party)
    pick_date.go(confirmed, end_reason="completed")
    confirmed >> end
    wrong_person >> end
    unclear >> to_staff
    large_group >> to_staff
    callback_ask >> callback_bye >> end

    # A rule that can interrupt any step once the caller says they are busy
    busy = Interrupt(when=can_talk.is_(False), to=callback_ask, skip_tags=["closing"],
                     needs=[is_right_person], end_reason="callback_requested")

    outcomes = {"completed": "Booked", "callback_*": "Callback", "too_large_*": "Handed To Staff",
                "handoff": "Handed To Staff", "wrong_person": "Wrong Person",
                "caller_hung_up": "Dropped"}
    default_outcome = "Unknown"
