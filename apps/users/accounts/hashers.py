"""Password hashing that fits the live server (build E66).

Django's Argon2 settings use 100 MiB of memory for every sign-in (memory_cost 102400 KiB,
parallelism 8). On the 512 MB server with two workers, that pushed an already-busy server
over its limit (the 18 Dec restart came 8 seconds after a sign-in). These are OWASP's
recommended minimum for Argon2id: 19 MiB, two passes, one lane.

The algorithm name stays "argon2", so every existing password still works; Django sees the
old settings in the stored hash and re-hashes it with these at that person's next sign-in.
"""

from django.contrib.auth.hashers import Argon2PasswordHasher


class SamwabArgon2PasswordHasher(Argon2PasswordHasher):
    time_cost = 2
    memory_cost = 19456  # KiB: 19 MiB
    parallelism = 1
