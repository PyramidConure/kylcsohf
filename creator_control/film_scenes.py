"""Scene order and shot placement for multi-scene projects."""

from .studio_store import uid

SCENE_FIELDS = {
    "name": "Название сцены",
    "act": "Акт или глава",
    "location": "Место и время",
    "purpose": "Действие и задача сцены",
    "dialogue": "Диалоги",
}


def new_scene(name):
    return dict.fromkeys(SCENE_FIELDS, "") | {"id": uid(), "name": name}


def scenes_for(state):
    """Include scene names from older projects and from the existing director."""
    entries = list(state.get("scenes", []))
    known = {scene["name"] for scene in entries}
    for shot in state["shots"]:
        name = shot["scene"]
        if name.strip() and name not in known:
            # Use a shot ID so repeated reads and UI refreshes keep the same scene selection.
            entries.append(dict.fromkeys(SCENE_FIELDS, "") | {"name": name, "id": f"legacy-{shot['id']}"})
            known.add(name)
    return entries


def scene_for(state, identifier):
    scene = next((scene for scene in scenes_for(state) if scene["id"] == identifier), None)
    if scene is None:
        raise ValueError("Выберите сцену.")
    return scene


def place_shots(state, shots, scene_name):
    """Insert new shots after their scene's existing material or before the next scene."""
    for shot in shots:
        shot["scene"] = scene_name
    names = [row["name"] for row in scenes_for(state)]
    last = max((i for i, shot in enumerate(state["shots"]) if shot["scene"] == scene_name), default=-1)
    if last >= 0:
        state["shots"][last + 1:last + 1] = shots
        return
    following = set(names[names.index(scene_name) + 1:]) if scene_name in names else set()
    before = next((i for i, shot in enumerate(state["shots"]) if shot["scene"] in following), len(state["shots"]))
    state["shots"][before:before] = shots


def shift_scene(state, identifier, step):
    order = scenes_for(state)
    scene = scene_for(state, identifier)
    index = order.index(scene)
    adjacent = index + step
    if not 0 <= adjacent < len(order):
        return False
    order[index], order[adjacent] = order[adjacent], order[index]
    state["scenes"] = order
    positions = {scene["name"]: rank for rank, scene in enumerate(order)}
    named = sorted((shot for shot in state["shots"] if shot["scene"] in positions),
                   key=lambda shot: positions[shot["scene"]])
    ordered = iter(named)
    state["shots"] = [next(ordered) if shot["scene"] in positions else shot for shot in state["shots"]]
    return True
