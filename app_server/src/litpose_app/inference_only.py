"""Refusals for an inference-only project (``project.yaml`` has ``pretrained``).

Such a project runs only its pre-trained models: the server refuses training, EKS, other
models and label data, whatever the client (the UI also hides these)."""

from __future__ import annotations

from fastapi import HTTPException, status

from litpose_app.datatypes import Project


def reject_inference_only(project: Project, what: str) -> None:
    """A 400 for an inference-only project, which runs only its pre-trained models."""
    if project.config.pretrained is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"This project is inference only: it {what}. It runs its pre-trained models.",
        )
