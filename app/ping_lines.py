"""The line a ping opens with. Every joke is at the server admin's expense, never
the person pinging. A shuffle bag means no repeats until every line has been used."""

from __future__ import annotations

import random

LINES = [
    "**{title}** is stuck and your server is just sitting there like a fucking paperweight.",
    "Breaking news: local man's homelab can't find **{title}**. More at 11.",
    "Someone wants **{title}** and qBittorrent is out here doing absolutely fuck all.",
    "You had one job. One. **{title}** says hi from the void.",
    "**{title}** is stuck. Have you tried turning your entire life off and on again?",
    "Your *arr stack is held together with duct tape and prayers, and **{title}** just snapped the tape.",
    "Congrats, you built a Netflix that can't find **{title}**. Truly a visionary.",
    "**{title}** isn't downloading. Your Proxmox dreams are crying.",
    "Hey dumbass, **{title}** is stuck. Love you though.",
    "The torrent gods have rejected **{title}**. Go make a sacrifice to Prowlarr.",
    "**{title}** is stalled. Zero seeders, zero dignity, zero excuses.",
    "Your server called. It wants to talk about **{title}**. It's not good news.",
    "Somewhere a seedbox is laughing at you. **{title}** is stuck.",
    "**{title}** is stuck and it's 100% your fault. Probably DNS. It's always DNS.",
    "Ryan.exe has stopped responding. Also **{title}** is stuck.",
    "Bro spent 40 hours on a homelab so **{title}** could fail to download. Worth it.",
    "**{title}**: still not here. Your uptime monitor is lying to you.",
    "Wake the fuck up, samurai. **{title}** needs downloading.",
    "**{title}** is stuck. Maybe sell the server and buy a Roku like a normal person.",
    "Reminder that you're the IT department, and the IT department has a ticket: **{title}**.",
    "Your Docker containers are vibing while **{title}** rots in the queue. Deal with it.",
    "**{title}** didn't make it. Sonarr tried its best. You, however, did not.",
    "Error 418: admin is a teapot. **{title}** is stuck.",
    "**{title}** is stuck. Go touch some cables.",
    "Fun fact: **{title}** has been waiting longer than your last git commit message made sense.",
    "Who could've guessed self-hosting would mean hosting your own problems? **{title}** is stuck.",
    "The board says **{title}** is stuck, and the board does not lie. You do.",
    "**{title}** is stuck. Your homelab is a very expensive space heater right now.",
    "Ding ding, help desk! **{title}** is stuck and the help desk is you, dipshit.",
    "Alert: **{title}** is stuck. Please put down whatever you're tinkering with and fix the thing that matters.",
    "Imagine paying for streaming. Couldn't be you. Anyway, **{title}** is fucked.",
    "**{title}** is stuck. Decluttarr's probably on it, but you're getting yelled at anyway.",
    "If **{title}** were a pull request it'd be stuck in review forever, just like your side projects.",
    "Your server has the reliability of a gas station hot dog. **{title}** is stuck.",
    "Paging Dr. Homelab: **{title}** is flatlining.",
    "**{title}** is stuck. Somewhere, a Reddit r/selfhosted post is laughing at you.",
    "Achievement unlocked: \"Couldn't download **{title}**\". 0.1% of admins have this. Congrats?",
    "Not to be dramatic, but **{title}** being stuck is the worst thing to ever happen.",
    "**{title}** is stuck. Time to open 47 browser tabs and pretend you know what you're doing.",
    "Your *arr stack just bricked on **{title}**. Classic you.",
]


class ShuffleBag:
    def __init__(self, items: list[str], rng: random.Random | None = None):
        self._items = list(items)
        self._rng = rng or random.Random()
        self._bag: list[str] = []
        self._last: str | None = None

    def next(self) -> str:
        if not self._bag:
            self._bag = self._items[:]
            self._rng.shuffle(self._bag)
            # Don't repeat across a refill boundary either.
            if len(self._bag) > 1 and self._bag[-1] == self._last:
                self._bag[0], self._bag[-1] = self._bag[-1], self._bag[0]
        self._last = self._bag.pop()
        return self._last


bag = ShuffleBag(LINES)
