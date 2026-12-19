"""The pre-trained model families an inference-only project can use.

An inference-only project names one family in ``project.yaml`` (``pretrained: mightymouse``).
The family fixes the project's keypoint names and view setup, and its sizes are the only
models the project can hold. Each size is one of LP's published models, by its fixed name
(never a moving alias), so a later LP release doesn't change what a project runs.

The app adds what LP doesn't say yet (draft LP issue LP-4): a title, the download size, the
licence and the keypoint names, which the Create project dialog needs before anything is
downloaded. After a download the server checks the names against LP's own ``config.yaml``.

A new family is one entry in ``FAMILIES`` (once LP publishes its models).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PretrainedSize:
    """One published model of a family."""

    name: str  # LP's fixed name, e.g. mightymouse-v14-base
    label: str  # Base, Small
    size_mb: int
    note: str
    # Its backbone is a ViT: "Frames at a time" before LP's config.yaml is in the download
    # cache (a copied project); once it is, LP's config decides.
    vit: bool


@dataclass(frozen=True)
class PretrainedFamily:
    id: str
    title: str
    summary: str
    license_id: str
    license_name: str
    license_url: str
    keypoint_names: tuple[str, ...]
    # In the order shown; the first is the default.
    sizes: tuple[PretrainedSize, ...]
    # The family's models read one camera at a time; a project of it is single view.
    single_view: bool = True


CC_BY_NC = ("cc-by-nc-4.0", "CC BY-NC 4.0", "https://creativecommons.org/licenses/by-nc/4.0/")

# data.keypoint_names of LP 2.5.0's scripts/configs/mighty-mouse/config_mighty-mouse.yaml,
# which is also the config.yaml LP publishes with the models.
MIGHTY_MOUSE_KEYPOINTS = (
    "eye_back_left", "eye_back_right", "eye_bottom_left", "eye_bottom_right",
    "eye_front_left", "eye_front_right", "eye_top_left", "eye_top_right",
    "pupil_center_left", "pupil_center_right", "upperlip_right", "upperlip_left",
    "tongue_end_right", "tongue_end_left", "nose_tip", "nose_top", "nose_bottom", "mouth",
    "lowerlip", "tongue_tip", "pad_top_left", "pad_top_right", "pad_side_left",
    "pad_side_right", "ear_top_left", "ear_top_right", "ear_tip_left", "ear_tip_right",
    "ear_bottom_left", "ear_bottom_right", "ear_base_left", "ear_base_right", "wrist_left",
    "wrist_right", "d1_tip_left", "d1_tip_right", "d2_tip_left", "d2_tip_right",
    "d3_tip_left", "d3_tip_right", "d4_tip_left", "d4_tip_right",
)

FAMILIES: dict[str, PretrainedFamily] = {
    "mightymouse": PretrainedFamily(
        id="mightymouse",
        title="Mighty Mouse",
        summary=(
            "Finds 42 points on a mouse's face, ears and front paws, with no labeling or "
            "training. Works best on head-fixed mice filmed from the side or the front of "
            "the face."
        ),
        license_id=CC_BY_NC[0],
        license_name=CC_BY_NC[1],
        license_url=CC_BY_NC[2],
        keypoint_names=MIGHTY_MOUSE_KEYPOINTS,
        sizes=(
            PretrainedSize(
                name="mightymouse-v14-base",
                label="Base",
                size_mb=345,
                vit=True,
                note="The most accurate. Best with an NVIDIA graphics card.",
            ),
            PretrainedSize(
                name="mightymouse-v14-small",
                label="Small",
                size_mb=87,
                vit=True,
                note="About a quarter of the size and faster. For laptops and computers "
                "without an NVIDIA graphics card.",
            ),
        ),
    ),
}


def family_of(model_name: str) -> PretrainedFamily | None:
    """The family a published model belongs to, or None if the app doesn't offer it."""
    for family in FAMILIES.values():
        if any(s.name == model_name for s in family.sizes):
            return family
    return None


def size_of(model_name: str) -> PretrainedSize | None:
    """The registry entry of a published model, or None if the app doesn't offer it."""
    family = family_of(model_name)
    if family is None:
        return None
    return next(s for s in family.sizes if s.name == model_name)
