"""Lo que solo funciona con el backend en la PC de quien usa la app."""

from __future__ import annotations

from fastapi import HTTPException, status

from ...core import config


def solo_local() -> None:
    """Las ventanas de Windows abren en la PC del backend: en un servidor no."""
    if not config.DIALOGOS_LOCALES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"mensaje": "Guardar con ventana de Windows solo funciona con el backend en esta PC."},
        )
