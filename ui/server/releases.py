"""Releases of the network repository (docs/plans/HOME-CORE.md, 3.4).

A release is an annotated tag named by date and a counter, 2026-12-12.1,
with a code name in its message. This module holds the names; making,
listing and selecting releases build on it.
"""

import datetime
import random
import re

TAG_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.([1-9]\d*)$")
CODE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")

# Code names are made the way Docker names containers: an adjective and the
# surname of a notable scientist or engineer.
ADJECTIVES = """
admiring adoring agitated amazing angry awesome blissful bold boring brave busy charming clever compassionate
competent condescending confident cool cranky crazy dazzling determined distracted dreamy eager ecstatic elastic
elated elegant eloquent epic exciting fervent festive flamboyant focused friendly frosty funny gallant gifted goofy
gracious great happy hardcore heuristic hopeful hungry infallible inspiring intelligent interesting jolly jovial
keen kind laughing loving lucid magical modest musing mystifying naughty nervous nice nifty nostalgic objective
optimistic peaceful pedantic pensive practical priceless quirky quizzical recursing relaxed reverent romantic sad
serene sharp silly sleepy stoic strange stupefied suspicious sweet tender thirsty trusting unruffled upbeat vibrant
vigilant vigorous wizardly wonderful xenodochial youthful zealous zen
""".split()

SURNAMES = """
agnesi albattani allen almeida archimedes ardinghelli aryabhata austin babbage banach bardeen bartik bassi beaver
bell benz bhabha bhaskara blackburn blackwell bohr booth borg bose bouman boyd brahmagupta brattain brown buck
burnell cannon carson cartwright carver cerf chandrasekhar chaplygin chatelet chatterjee chebyshev cohen chaum
clarke colden cori cray curie curran darwin davinci dewdney dhawan diffie dijkstra dirac driscoll dubinsky easley
edison einstein elbakyan elgamal elion ellis engelbart euclid euler faraday feistel fermat fermi feynman franklin
gagarin galileo galois ganguly gates gauss germain goldberg goldstine goldwasser golick goodall gould greider
grothendieck haibt hamilton haslett hawking heisenberg hellman hermann herschel hertz heyrovsky hodgkin hofstadter
hoover hopper hugle hypatia ishizaka jackson jang jemison jennings jepsen johnson joliot jones kalam kapitsa kare
keldysh keller kepler khayyam khorana kilby kirch knuth kowalevski lalande lamarr lamport leakey leavitt lederberg
lehmann lewin lichterman liskov lovelace lumiere mahavira margulis matsumoto maxwell mayer mccarthy mcclintock
mclaren mclean mcnulty meitner mendel mendeleev meninsky merkle mestorf mirzakhani montalcini moore morse moser
murdock napier nash neumann newton nightingale nobel noether northcutt noyce panini pare pascal pasteur payne
perlman pike poincare poitras proskuriakova ptolemy raman ramanujan rhodes ride ritchie robinson roentgen rosalind
rubin saha sammet sanderson satoshi shamir shannon shaw shirley shockley shtern sinoussi snyder solomon spence
stonebraker sutherland swanson swartz swirles taussig tesla tharp thompson torvalds tu turing varahamihira
vaughan villani visvesvaraya volhard wescoff wilbur wiles williams williamson wilson wing wozniak wright wu yalow
yonath zhukovsky
""".split()


class ReleaseError(ValueError):
    """A release problem to show as it is: the message says why."""


def tag_name(existing, today=None):
    """The next tag for today: <date>.<n>, one more than today's highest."""
    today = today or datetime.date.today()
    day = today.isoformat()
    counters = [int(m.group(2)) for m in map(TAG_RE.match, existing) if m and m.group(1) == day]
    return f"{day}.{max(counters, default=0) + 1}"


def check_code_name(name, used):
    """The code name, checked: lowercase letters, digits, _ and -, at most
    40 characters, not used by another release. Raises ReleaseError."""
    name = (name or "").strip()
    if not CODE_NAME_RE.match(name):
        raise ReleaseError("A code name is lowercase letters, digits, '_' and '-', starting with a letter or "
                         "digit, at most 40 characters, such as eager_turing.")
    if name in set(used):
        raise ReleaseError(f"{name} is already the code name of another release.")
    return name


def make_code_name(used, rng=random):
    """An unused adjective_surname. After many tries (all but impossible
    with these lists), adds a number, as Docker does."""
    used = set(used)
    for _ in range(200):
        name = f"{rng.choice(ADJECTIVES)}_{rng.choice(SURNAMES)}"
        if name not in used:
            return name
    base = f"{rng.choice(ADJECTIVES)}_{rng.choice(SURNAMES)}"
    n = 2
    while f"{base}{n}" in used:
        n += 1
    return f"{base}{n}"
