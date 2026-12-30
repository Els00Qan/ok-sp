"""Stable script names for on-field meters. No image libraries in the parser."""

# The first name is the default for slot() and spend(). A shared skill
# silhouette alone is not evidence that two characters share a meter.
ROLE_SLOTS = {
    '1001': ('ammo', 'charge'),
    '1002': ('ammo', 'charge'),  # The other detective has the same two resources.
    '1006': ('experience', 'instinct'),
    '1011': ('rpm',),
    '1501': ('gauge',),
    '1502': ('gauge',),
    '1505': ('fluff', 'sugar'),
    '1509': ('lance', 'heavy'),
}
SLOT_NAMES = tuple(dict.fromkeys(name for names in ROLE_SLOTS.values() for name in names))


def slot_names(rid=None):
    return ROLE_SLOTS.get(rid, ())


def slot_ready(rid=None):
    return rid in ROLE_SLOTS
