"""Canonical event content (mirrors organiser frontend defaults).

Plain QR/checkpoint *names* only — never secrets. Fresh tokens are generated
per team-puzzle at seed time and printed ONCE for the organiser to print.
"""
TEAMS = [
    ("TH-01", "Quantum Cipher"),
    ("TH-02", "Neural Net Ninjas"),
    ("TH-03", "Gradient Descents"),
    ("TH-04", "Turing Titans"),
    ("TH-05", "Cyber Sentinels"),
    ("TH-06", "Hex Hounds"),
    ("TH-07", "Kernel Panic"),
    ("TH-08", "Signal Runners"),
]

CHECKPOINTS = [
    # id, code, name, x_pct, y_pct (image-relative, organiser-defined)
    ("CP-01", "R1", "Medha Bhavan / Garden 1", 68.0, 30.0),
    ("CP-02", "R2", "Pond 2 North Promenade", 76.0, 58.0),
    ("CP-03", "R3", "Goushala & Gate 2 Sector", 32.0, 63.0),
    ("CP-04", "R4", "School of Math Sciences Colonnade", 44.0, 48.0),
    ("CP-05", "R5", "Pond 3 & Hostels 1/2 Quad", 54.0, 82.0),
]

RIDDLES = [
    (1, "THE SCHOLAR'S GATEWAY",
     "Where ancient palm leaves meet digital brains, wisdom flowers where the twin gardens reign. Find the inscription beneath the oldest banyan.",
     [("Examine the entryway colonnade facing the western gate.", 2),
      ("Look for the inscribed granite pillar beneath the heritage archway.", 3),
      ("The beacon is posted beside the garden alpha portal.", 5)], "CP-01"),
    (2, "REFLECTIONS OF ZERO",
     "Still water mirrors the cloudy dome, counting equations until scholars return home. Seek the northern gazebo facing the water.",
     [("North perimeter walkway of the second water body.", 2),
      ("Face the reflection pavilion at the promenade bend.", 3),
      ("The beacon is fixed on the gazebo verification plate.", 5)], "CP-02"),
    (3, "THE GEOMETRIC HERITAGE",
     "Where Sanskrit chants blend with proofs in prime numbers. Walk beneath the colonnade where the stone cow gazes.",
     [("Eastern sector colonnade near the secondary gate.", 2),
      ("Look for the carved stone marker under the arch.", 3),
      ("Scan the tactical marker at the base of the central pedestal.", 5)], "CP-03"),
    (4, "THE SANCTUARY OF WISDOM",
     "At the architectural crown of Prajna Bhavan, the center of all axes. Stand at the rotunda steps to claim your prize.",
     [("Heritage wing reading rotunda entrance.", 2),
      ("Near the traditional carved teak display panel.", 3),
      ("The beacon is mounted on the archival registry stanchion.", 5)], "CP-04"),
    (5, "THE CELESTIAL PINNACLE",
     "Under the towering spire where cosmic rays reflect upon sacred domes. Seek the southern courtyard beacon by the meditation grove.",
     [("Southern courtyard portico facing the botanical quadrangle.", 2),
      ("Beneath the commemorative sun-symbol marble relief.", 3),
      ("Scan the master core checkpoint marker to seal victory.", 5)], "CP-05"),
]
