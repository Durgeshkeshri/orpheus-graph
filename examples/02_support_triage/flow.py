"""A support-triage call: a different domain from the table-booking example.

It exercises retries with a fallback, a rule that ends the call, signals for a human hand-off,
and outcome labels, using only the public API.
"""

import orpheus_graph as orp
from orpheus_graph import Ask, Bool, Choice, Finish, Interrupt, Say, Str


class SupportTriage(orp.Flow, version="1.0.0"):
    # What we collect
    product = Str()
    severity = Choice(["low", "medium", "high", "critical"])
    wants_human = Bool()
    summary = Str()

    # What the agent says and asks
    greeting = Say("Thanks for calling support.")
    ask_product = Ask("Which product do you need help with?", slot=product, retries=2,
                      retry_text="Sorry, which product?", exhausted=orp.Goto("escalate"))
    ask_severity = Ask("How badly is it affecting you: low, medium, high or critical?",
                       slot=severity)
    ask_summary = Ask("Please describe the problem in a sentence.", slot=summary)
    ticket = Say("I've opened a ticket for {product}. Goodbye.", wait=True)
    escalate = Say("I'll connect you to an engineer now.", wait=True)
    done = Finish()
    handoff = Finish("handoff", signals=[orp.Signal("handoff", slots=["product", "severity",
                                                                       "summary"])])

    # Where it goes
    greeting >> ask_product >> ask_severity
    ask_severity.go(escalate, when=severity.in_(["high", "critical"]),
                    end_reason="urgent_escalation")
    ask_severity.go(ask_summary, when=severity.in_(["low", "medium"]))
    ask_summary.go(ticket, end_reason="ticket_created")
    ticket >> done
    escalate >> handoff

    # A caller can ask for a person at any point
    asks_for_human = Interrupt(when=wants_human.is_(True), to=handoff, end_reason="human_requested")

    outcomes = {"ticket_created": "Ticket", "urgent_escalation": "Escalated",
                "human_requested": "Escalated", "handoff": "Escalated"}
    default_outcome = "Unknown"
