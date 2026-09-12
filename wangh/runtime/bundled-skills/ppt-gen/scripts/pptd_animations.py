"""PPTD entrance effects, using the timing structure of the upstream sample decks."""

from pptx.oxml.xmlchemy import OxmlElement


def element(parent, tag, **attributes):
    child = OxmlElement(tag)
    for name, value in attributes.items():
        child.set(name, str(value))
    parent.append(child)
    return child


def add_animations(slide, animations, shapes):
    if not animations:
        return 0
    timing = OxmlElement("p:timing")
    next_id = 0

    def clock(parent, **attributes):
        nonlocal next_id
        next_id += 1
        return element(parent, "p:cTn", id=next_id, **attributes)

    def condition(parent, delay=0, **attributes):
        return element(element(parent, "p:stCondLst"), "p:cond", delay=delay, **attributes)

    def behavior(parent, shape_id, duration, attribute=None):
        node = element(parent, "p:cBhvr")
        clock(node, dur=duration, fill="hold")
        element(element(node, "p:tgtEl"), "p:spTgt", spid=shape_id)
        if attribute:
            element(element(node, "p:attrNameLst"), "p:attrName").text = attribute
        return node

    def animate_number(parent, shape_id, duration, attribute, start, finish):
        animation = element(parent, "p:anim", calcmode="lin", valueType="num")
        behavior(animation, shape_id, duration, attribute).set("additive", "base")
        values = element(animation, "p:tavLst")
        for moment, value in ((0, start), (100000, finish)):
            kind = "p:fltVal" if isinstance(value, (float, int)) else "p:strVal"
            element(element(element(values, "p:tav", tm=moment), "p:val"), kind, val=value)

    root = clock(element(element(timing, "p:tnLst"), "p:par"), dur="indefinite", restart="never", nodeType="tmRoot")
    sequence = element(element(root, "p:childTnLst"), "p:seq", concurrent=1, nextAc="seek")
    main = clock(sequence, dur="indefinite", nodeType="mainSeq")
    groups = element(main, "p:childTnLst")
    builds = element(timing, "p:bldLst")
    group_id, start, previous_duration = -1, 0, 0
    group = None
    built = set()
    presets = {"appear": (1, 0), "fade-in": (10, 0), "fly-in": (2, 4), "zoom-in": (23, 16)}
    allowed = {"elementId", "effect", "trigger", "direction", "durationMs", "delayMs", "easing", "repeat"}
    for spec in animations:
        extra = set(spec) - allowed
        if extra:
            raise ValueError(f"Unsupported animation fields: {', '.join(sorted(extra))}")
        effect, target = spec["effect"], spec["elementId"]
        if effect not in presets:
            raise ValueError(f"Unsupported animation {effect!r}; use appear, fade-in, fly-in, or zoom-in")
        if target not in shapes:
            raise ValueError(f"Animation references missing element {target!r}")
        trigger = spec.get("trigger", "onClick")
        if trigger not in ("onClick", "withPrevious", "afterPrevious"):
            raise ValueError(f"Invalid animation trigger: {trigger}")
        direction = spec.get("direction", "up")
        if direction not in ("up", "down", "left", "right"):
            raise ValueError(f"Invalid animation direction: {direction}")
        duration = 1 if effect == "appear" else int(spec.get("durationMs", 500))
        delay, repeat = int(spec.get("delayMs", 0)), spec.get("repeat", 1)
        if duration <= 0 or delay < 0 or not isinstance(repeat, int) or repeat < 1:
            raise ValueError("Animation duration and repeat must be positive; delay must be nonnegative")
        if group is None or trigger == "onClick":
            group_id += 1
            group_clock = clock(element(groups, "p:par"), fill="hold")
            condition(group_clock, "indefinite")
            if group_id == 0 and trigger != "onClick":
                automatic = element(group_clock.find("{*}stCondLst"), "p:cond", evt="onBegin", delay=0)
                element(automatic, "p:tn", val=main.get("id"))
            group = element(group_clock, "p:childTnLst")
            start = 0
        elif trigger == "afterPrevious":
            start += previous_duration
        start += delay
        previous_duration = duration * repeat

        scheduled = clock(element(group, "p:par"), fill="hold")
        condition(scheduled, start)
        preset, subtype = presets[effect]
        if effect == "fly-in":
            subtype = {"up": 4, "down": 1, "left": 2, "right": 8}[direction]
        effect_clock = clock(
            element(element(scheduled, "p:childTnLst"), "p:par"),
            presetID=preset, presetClass="entr", presetSubtype=subtype,
            fill="hold", grpId=group_id,
            nodeType={"onClick": "clickEffect", "withPrevious": "withEffect", "afterPrevious": "afterEffect"}[trigger],
        )
        easing = spec.get("easing", "linear")
        if easing not in ("linear", "ease-in", "ease-out", "ease-in-out"):
            raise ValueError(f"Invalid animation easing: {easing}")
        if easing in ("ease-in", "ease-in-out"):
            effect_clock.set("accel", "50000" if easing == "ease-in-out" else "100000")
        if easing in ("ease-out", "ease-in-out"):
            effect_clock.set("decel", "50000" if easing == "ease-in-out" else "100000")
        if repeat != 1:
            effect_clock.set("repeatCount", str(repeat * 1000))
        condition(effect_clock)
        effects = element(effect_clock, "p:childTnLst")
        shape_id = shapes[target].shape_id
        visibility = element(effects, "p:set")
        behavior(visibility, shape_id, 1, "style.visibility")
        element(element(visibility, "p:to"), "p:strVal", val="visible")
        if effect == "fade-in":
            behavior(element(effects, "p:animEffect", transition="in", filter="fade"), shape_id, duration)
        elif effect == "fly-in":
            axis = "ppt_y" if direction in ("up", "down") else "ppt_x"
            origin = {"up": "1+#ppt_h/2", "down": "-#ppt_h/2", "left": "1+#ppt_w/2", "right": "-#ppt_w/2"}[direction]
            animate_number(effects, shape_id, duration, axis, origin, f"#{axis}")
        elif effect == "zoom-in":
            for axis in ("ppt_w", "ppt_h"):
                animate_number(effects, shape_id, duration, axis, 0, f"#{axis}")
        if shape_id not in built:
            if shapes[target].has_table:
                element(element(builds, "p:bldGraphic", spid=shape_id, grpId=group_id), "p:bldAsOne")
            elif shapes[target].has_text_frame:
                element(builds, "p:bldP", spid=shape_id, grpId=group_id, animBg=1)
            built.add(shape_id)

    for name, event in (("prevCondLst", "onPrev"), ("nextCondLst", "onNext")):
        event_condition = element(element(sequence, f"p:{name}"), "p:cond", evt=event, delay=0)
        element(element(event_condition, "p:tgtEl"), "p:sldTgt")
    slide._element.insert_element_before(timing, "p:extLst")
    return len(animations)
