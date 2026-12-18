"""What the seller reads about a photo (screens brief, "Wording rules" 4: name the slot and
the fix, never a score). The frontend may use its own words for each ``reason`` code."""

from apps.inventory.submissions.enums import QualityReason as R

_FIXES = {
    R.UNREADABLE: "We couldn't open your {slot} photo. Please upload it again.",
    R.TOO_SMALL: "Your {slot} photo is too small. Use your phone's full camera, not a "
    "screenshot or a cropped photo.",
    R.TOO_DARK: "Your {slot} photo is too dark. Move to daylight or turn on more light.",
    R.TOO_BRIGHT: "Your {slot} photo is too bright. Move out of direct sunlight.",
    R.TOO_BLURRY: "Your {slot} photo is blurry. Hold the phone still and tap to focus.",
    R.GLARE: "Your {slot} photo has glare. Tilt the bag or move away from direct light.",
    R.REUSED_PHOTO: "Your {slot} photo has been used before. Take a new photo of your bag.",
    R.NOT_A_BAG: "We couldn't see your bag in the {slot} photo. Follow the guide photo for "
    "this shot.",
    R.WRONG_ANGLE: "Your {slot} photo doesn't show what this shot needs. Follow the guide "
    "photo for this shot.",
    R.CODE_NOT_VISIBLE: "We can't see your session code in your {slot} photo. Put the paper "
    "with the code next to the bag, in the picture, and take it again.",
    R.CODE_WRONG: "The code in your {slot} photo isn't this session's code. Write the code "
    "on your camera screen on the paper and take it again.",
    R.CHECK_FAILED: "We couldn't check your {slot} photo. Please upload it again.",
}


def photo_fix(reason: str, slot_name: str) -> str:
    template: str = _FIXES.get(reason, _FIXES[R.CHECK_FAILED])  # type: ignore[call-overload]
    return template.format(slot=slot_name.lower())


def more_detail(slot_name: str) -> str:
    """A photo staff asked for again (build E41): nothing wrong with the photo itself."""
    return (
        f"We couldn't see enough detail in your {slot_name.lower()} photo. Please take it "
        "again in daylight."
    )


def name_list(names: list[str]) -> str:
    """ "base", "base and interior", "base, interior and the date code"."""
    names = [name.lower() for name in names]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def missing_photos(names: list[str]) -> str:
    count = len(names)
    photos = "photo" if count == 1 else "photos"
    return f"We need {count} more {photos} before we can check your bag: {name_list(names)}."
