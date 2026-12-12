"""Matching faces to named people, and grouping the faces nobody named yet.

Each face is described by 128 numbers (an SFace embedding, scaled to length
1), so the similarity of two faces is their dot product: about 1.0 for
the same photo, above ~0.36 for the same person, lower for strangers.
"""
from __future__ import annotations

import random

import numpy as np

from . import config

CHUNK = 2048
MAX_REFS_PER_PERSON = 400


def normalize(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float32)
    if m.size == 0:
        return m.reshape(0, m.shape[-1] if m.ndim == 2 else 128)
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return m / n


def match_to_people(face_ids: np.ndarray, faces: np.ndarray,
                    ref_people: list[int], refs: np.ndarray,
                    rejects: dict[int, set[int]] | None = None,
                    auto: float = config.MATCH_AUTO, suggest: float = config.MATCH_SUGGEST,
                    margin: float = config.MATCH_MARGIN) -> list[tuple[int, int | None, float, str]]:
    """For each face, decide (face id, person id, score, decision).

    decision is 'auto' (put it in that person's album), 'suggest' (ask
    "Is this ...?") or 'none'. A person's score is the average of the three
    closest faces you confirmed for them, which is steadier than one face.
    """
    rejects = rejects or {}
    out: list[tuple[int, int | None, float, str]] = []
    if len(face_ids) == 0:
        return out
    if refs.shape[0] == 0:
        return [(int(i), None, 0.0, "none") for i in face_ids]

    faces = normalize(faces)
    refs = normalize(refs)
    people = sorted(set(ref_people))
    ref_people_arr = np.asarray(ref_people)
    cols: dict[int, np.ndarray] = {}
    rng = np.random.default_rng(7)
    for p in people:
        idx = np.flatnonzero(ref_people_arr == p)
        if len(idx) > MAX_REFS_PER_PERSON:
            idx = np.sort(rng.choice(idx, MAX_REFS_PER_PERSON, replace=False))
        cols[p] = idx

    for start in range(0, len(face_ids), CHUNK):
        sims = faces[start:start + CHUNK] @ refs.T          # (chunk, refs)
        scores = np.full((sims.shape[0], len(people)), -1.0, dtype=np.float32)
        for j, p in enumerate(people):
            s = sims[:, cols[p]]
            k = min(3, s.shape[1])
            if k == 1:
                scores[:, j] = s[:, 0]
            else:
                top = -np.partition(-s, k - 1, axis=1)[:, :k]
                scores[:, j] = top.mean(axis=1)
        for r in range(scores.shape[0]):
            fid = int(face_ids[start + r])
            row = scores[r].copy()
            for p in rejects.get(fid, ()):
                if p in people:
                    row[people.index(p)] = -1.0
            order = np.argsort(-row)
            best = float(row[order[0]])
            second = float(row[order[1]]) if len(order) > 1 else -1.0
            pid = people[int(order[0])]
            if best >= auto and best - second >= margin:
                out.append((fid, pid, best, "auto"))
            elif best >= suggest:
                out.append((fid, pid, best, "suggest"))
            else:
                out.append((fid, None, best, "none"))
    return out


def group_faces(face_ids: np.ndarray, faces: np.ndarray, link: float = config.GROUP_LINK,
                k: int = 15, rounds: int = 25, seed: int = 11) -> dict[int, int | None]:
    """Group faces that look like the same person ("Chinese whispers").

    Returns {face id: group number}, numbered from 1 by group size, largest
    first. Faces that match nobody get None.
    """
    n = len(face_ids)
    if n == 0:
        return {}
    faces = normalize(faces)
    neigh: list[list[tuple[int, float]]] = [[] for _ in range(n)]
    kk = min(k + 1, n)
    for start in range(0, n, CHUNK):
        sims = faces[start:start + CHUNK] @ faces.T
        if kk < n:
            idx = np.argpartition(-sims, kk - 1, axis=1)[:, :kk]
        else:
            idx = np.tile(np.arange(n), (sims.shape[0], 1))
        for r in range(sims.shape[0]):
            i = start + r
            for j in idx[r]:
                j = int(j)
                s = float(sims[r, j])
                if j != i and s >= link:
                    neigh[i].append((j, s))
    # make links two-way
    sym: list[dict[int, float]] = [dict() for _ in range(n)]
    for i in range(n):
        for j, s in neigh[i]:
            sym[i][j] = max(s, sym[i].get(j, 0.0))
            sym[j][i] = max(s, sym[j].get(i, 0.0))

    labels = list(range(n))
    order = list(range(n))
    rnd = random.Random(seed)
    for _ in range(rounds):
        rnd.shuffle(order)
        changed = 0
        for i in order:
            if not sym[i]:
                continue
            votes: dict[int, float] = {}
            for j, s in sym[i].items():
                votes[labels[j]] = votes.get(labels[j], 0.0) + s
            best = max(votes.items(), key=lambda kv: (kv[1], -kv[0]))[0]
            if best != labels[i]:
                labels[i] = best
                changed += 1
        if not changed:
            break

    sizes: dict[int, int] = {}
    for lab in labels:
        sizes[lab] = sizes.get(lab, 0) + 1
    ranked = sorted((lab for lab, c in sizes.items() if c >= 2), key=lambda lab: (-sizes[lab], lab))
    number = {lab: i + 1 for i, lab in enumerate(ranked)}
    return {int(face_ids[i]): number.get(labels[i]) for i in range(n)}
