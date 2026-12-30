# -*- coding: utf-8 -*-
"""
Squarification de treemap en pur Python (Bruls, Huizing, van Wijk). Sans dépendance.

- Tri interne par taille décroissante (condition de qualité de l'algorithme) ;
  les rectangles sont renvoyés dans l'ORDRE D'ENTRÉE.
- Version itérative : aucune limite de récursion, complexité linéaire.
- Tailles nulles, négatives ou non finies : rectangle de surface nulle.
"""
from __future__ import annotations

import math

_EPS = 1e-12


def _worst_ratio(row: list[float], side: float) -> float:
    """Pire ratio d'aspect d'une rangée d'aires placée le long d'un côté `side`."""
    if not row or side <= 0:
        return float("inf")
    s = sum(row)
    mn = min(row)
    if s <= 0 or mn <= 0:
        return float("inf")
    side_sq, s_sq = side * side, s * s
    return max(side_sq * max(row) / s_sq, s_sq / (side_sq * mn))


def _place_row(areas: list[float], x: float, y: float, dx: float, dy: float):
    """Place une rangée le long du plus petit côté. Renvoie (rectangles, zone restante)."""
    s = sum(areas)
    rects = []
    if dx >= dy:  # colonne à gauche
        w = s / dy
        cur = y
        for a in areas:
            h = a / w
            rects.append((x, cur, w, h))
            cur += h
        return rects, (x + w, y, max(0.0, dx - w), dy)
    h = s / dx  # ligne en haut
    cur = x
    for a in areas:
        w = a / h
        rects.append((cur, y, w, h))
        cur += w
    return rects, (x, y + h, dx, max(0.0, dy - h))


def squarify(sizes: list[float], x: float, y: float, dx: float, dy: float) -> list[dict]:
    """Retourne, pour chaque taille (même ordre), un dict {x, y, dx, dy}."""
    n = len(sizes)
    if n == 0:
        return []

    def vide() -> dict:
        return {"x": x, "y": y, "dx": 0.0, "dy": 0.0}

    result: list[dict] = [vide() for _ in range(n)]
    if not (math.isfinite(dx) and math.isfinite(dy)) or dx <= 0 or dy <= 0:
        return result

    propres = []
    for s in sizes:
        try:
            v = float(s)
        except (TypeError, ValueError):
            v = 0.0
        propres.append(v if math.isfinite(v) and v > 0 else 0.0)

    ordre = sorted((i for i in range(n) if propres[i] > 0), key=lambda i: propres[i], reverse=True)
    if not ordre:
        return result

    total = sum(propres[i] for i in ordre)
    facteur = dx * dy / total
    aires = [propres[i] * facteur for i in ordre]

    cx, cy, cdx, cdy = x, y, dx, dy
    debut = 0  # indice (dans `ordre`) du début de la rangée courante
    k = 0
    while k < len(ordre):
        cote = min(cdx, cdy)
        if cote <= _EPS:
            break  # plus de place (arrondis) : le reste garde une surface nulle
        rangee = aires[debut:k]
        if not rangee or _worst_ratio(rangee + [aires[k]], cote) <= _worst_ratio(rangee, cote):
            k += 1
            continue
        rects, (cx, cy, cdx, cdy) = _place_row(rangee, cx, cy, cdx, cdy)
        for idx, (rx, ry, rw, rh) in zip(ordre[debut:k], rects):
            result[idx] = {"x": rx, "y": ry, "dx": rw, "dy": rh}
        debut = k

    rangee = aires[debut:k]
    if rangee and min(cdx, cdy) > _EPS:
        rects, _ = _place_row(rangee, cx, cy, cdx, cdy)
        for idx, (rx, ry, rw, rh) in zip(ordre[debut:k], rects):
            result[idx] = {"x": rx, "y": ry, "dx": rw, "dy": rh}
    return result
