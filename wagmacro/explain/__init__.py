"""Plain-language layer: turns scores and data into a story a trader reads.

Nothing in this package changes a score. It reads the same numbers the
scorers read and says, in ordinary words, what they mean — cause, then
effect. Every sentence it writes is traceable to a number on the board or
to the reviewed event table in `guide.py`. It never free-writes about the
news, and it never guesses: an event it does not recognise gets no impact
line rather than an invented one.
"""
