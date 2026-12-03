from dataclasses import dataclass


@dataclass(frozen=True)
class Slot:
    """One class' allocation result within a batch."""

    cart: str | None = None
    rank: int | None = None

    @property
    def outcome(self):
        return 'NO_CART' if self.cart is None else 'ASSIGNED'


def assign_slots(preferences):
    """Allocate carts to classes, one cart per class and per cart.

    ``preferences`` is a sequence of ``(request, candidates)`` pairs in batch
    order, and each ``candidates`` is that class' own ordered list of usable
    carts (its alternative dispatch choices).  Each class first takes its
    highest-ranked cart that is still free; after every class has had that
    chance, only the classes still without a cart ask an augmenting-path search
    to move a holder onto one of that holder's alternatives, and only when no
    such rearrangement exists do they receive no cart.  Free-first keeps early
    classes on their first pick, and the augmenting search is still a maximum
    matching, so an early short-range class that must move to its alternative
    will not strand a later long-range class that can only finish its route on
    one particular cart.  Carts are already vetted by the policy layer, so a
    blocked or short-range cart never appears here.
    """
    owner = {}
    selected = [None] * len(preferences)

    def take(index, visited, free_only):
        for rank, cart in enumerate(preferences[index][1], 1):
            if cart in visited:
                continue
            visited.add(cart)
            incumbent = owner.get(cart)
            if incumbent is None or (not free_only and take(incumbent, visited, False)):
                owner[cart] = index
                selected[index] = Slot(cart, rank)
                return True
        return False

    for index, _ in enumerate(preferences):
        take(index, set(), True)
    for index, _ in enumerate(preferences):
        if selected[index] is None:
            take(index, set(), False)
    return tuple(selected[index] or Slot() for index in range(len(preferences)))
