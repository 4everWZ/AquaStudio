"""Bounded local composition for simple explicitly requested drawings.

A local fallback is not an image model or a successful learned stroke plan.
It chooses actual subject/setting/shape primitives and declines unsupported requests.
"""

from __future__ import annotations

import hashlib
import random
import re

from ...core.drawing import CanvasComposition, CreativePicture, GeometryComposition, SceneComposition

_COLORS = {
    "红": "#D9686C",
    "橙": "#E8A35D",
    "黄": "#EED28C",
    "绿": "#76A990",
    "青": "#65A5AE",
    "蓝": "#659BCB",
    "紫": "#9788C6",
    "粉": "#DFA6B9",
    "白": "#F3E9D7",
    "黑": "#283342",
    "red": "#D9686C",
    "orange": "#E8A35D",
    "yellow": "#EED28C",
    "green": "#76A990",
    "blue": "#659BCB",
    "purple": "#9788C6",
    "pink": "#DFA6B9",
    "white": "#F3E9D7",
    "black": "#283342",
}
_SCENES = (
    ("night", r"夜晚|夜空|夜景|星空|月亮|月光|月下|月夜|夜色|twilight|night|moon|stars"),
    ("sunset", r"日落|夕阳|晚霞|sunset|dusk"),
    ("sea", r"海边|海岸|沙滩|海面|大海|ocean|beach|seaside|shore"),
    ("park", r"草地|公园|花园|树林|forest|park|garden|meadow"),
    ("room", r"房间|室内|卧室|桌面|电脑桌|desk|room|indoors"),
)
_SUBJECTS = (
    (
        "pair",
        r"合照|合影|我们(?:两个|俩|两人)?|我和你|你和我|我和Aqua|Aqua和我|两个人|双人|"
        r"(?:一起|一块儿?)(?:喝(?:热茶|茶|咖啡)|吃蛋糕)|two (?:friends|people|companions)|portrait together",
    ),
    ("whale", r"鲸鱼|小鲸|蓝鲸|鲸|Aqua|whale"),
    ("cat", r"猫咪|小猫|猫猫|猫|cat"),
    ("human", r"人物剪影|人物示意|访客|一个人|human silhouette|a person"),
)
_OBJECTS = (
    ("flower", r"花束|一朵花|花朵|flower"),
    ("mug", r"咖啡|茶杯|热茶|喝茶|马克杯|coffee|mug"),
    ("book", r"书本|一本书|book"),
    ("cake", r"蛋糕|cake"),
)
_SHAPE = re.compile(
    r"(?:(红|橙|黄|绿|青|蓝|紫|粉|白|黑)(?:色)?\s*)?(圆形|圆圈|圆|三角形|方形|正方形|矩形|爱心)"
)
_EN_SHAPE = re.compile(
    r"(?:(red|orange|yellow|green|blue|purple|pink|white|black)\s+)?(circle|triangle|square|rectangle|heart)\b",
    re.I,
)
_UNSUPPORTED = re.compile(
    r"精确|比例尺|拟真|超写实|真实照片|指定真人|证件照|电路|网络结构|架构图|复杂流程|建筑图|机械结构|机甲|飞船|群像|三个人|四个人|五个人|3人|4人|realistic photo|schematic|circuit|technical diagram|exact dimensions",
    re.I,
)
_NEGATED = re.compile(
    r"(?:不要|不画|别画|不得出现|without|no\s+)(?:任何|一只|一个|一朵)?\s*(?:鲸|猫|人|海|月|星|花|圆|三角|方|红|蓝|whale|cat|human|moon|flower|circle|triangle)",
    re.I,
)


class Canvas:
    def __init__(self, background):
        self.background, self.strokes = background, []

    def add(self, op, color, points, width=None):
        item = {"op": op, "color": color, "points": [[int(x), int(y)] for x, y in points]}
        if width is not None:
            item["width"] = width
        self.strokes.append(item)

    def ellipse(self, c, x, y, xx, yy):
        self.add("ellipse", c, [(x, y), (xx, yy)])

    def rect(self, c, x, y, xx, yy):
        self.add("rect", c, [(x, y), (xx, yy)])

    def poly(self, c, *pts):
        self.add("polygon", c, pts)

    def line(self, c, w, *pts):
        self.add("line", c, pts, w)

    def sticker(self, cx, cy, kind, accent):
        # Bounded local coordinates, arranged as recognizable layered silhouettes.
        def e(c, x, y, xx, yy):
            self.ellipse(c, cx + x, cy + y, cx + xx, cy + yy)

        def p(c, *pts):
            self.poly(c, *[(cx + x, cy + y) for x, y in pts])

        def line(c, w, *pts):
            self.line(c, w, *[(cx + x, cy + y) for x, y in pts])

        ink = "#27384F"
        cream = "#F0DCCA"
        if kind == "whale":
            p("#467B9F", (36, 57), (95, 7), (97, -23), (121, -7), (151, -28), (144, 17), (97, 49), (55, 89))
            e(accent, -92, -126, 92, 80)
            e("#91C1D0", -73, -25, 76, 94)
            e(cream, -62, -87, 65, 22)
            p(
                accent,
                (-89, -49),
                (-79, -109),
                (-34, -141),
                (26, -137),
                (71, -110),
                (93, -48),
                (51, -60),
                (26, -81),
                (1, -46),
                (-22, -72),
                (-48, -45),
            )
        elif kind == "cat":
            p(accent, (-78, -35), (-88, -136), (-24, -99), (24, -99), (89, -136), (78, -35))
            e(accent, -91, -108, 91, 75)
            e(cream, -61, -50, 62, 32)
            line(ink, 3, (-71, 4), (-100, 8))
            line(ink, 3, (71, 4), (100, 8))
        else:
            p(accent, (-74, 27), (-45, -1), (43, -1), (74, 27), (94, 113), (-94, 113))
            e(cream, -47, -115, 47, 6)
            p(
                ink,
                (-55, -70),
                (-54, -112),
                (-25, -133),
                (34, -124),
                (54, -100),
                (53, -67),
                (24, -82),
                (-2, -72),
                (-29, -83),
            )
            line(ink, 8, (-18, 111), (-28, 151))
            line(ink, 8, (20, 111), (28, 151))
        for dx in (-32, 23):
            e(ink, dx, -51, dx + 16, -27)
            e("#D6EFF4", dx + 4, -48, dx + 10, -42)
        line("#805E73", 4, (-7, -11), (1, -5), (8, -11))
        e("#D79BA8", -55, -21, -40, -14)
        e("#D79BA8", 43, -21, 58, -14)

    def object(self, kind, x, y, accent):
        if kind == "flower":
            self.line("#497E6A", 8, [x, y + 55], [x, y + 170])
            self.poly("#75A38C", [x, y + 118], [x - 68, y + 92], [x - 38, y + 144], [x, y + 151])
            for dx, dy in ((-37, 0), (37, 0), (0, -37), (0, 37)):
                self.ellipse(accent, x + dx - 34, y + dy - 34, x + dx + 34, y + dy + 34)
            self.ellipse("#EFD38B", x - 24, y - 24, x + 24, y + 24)
        elif kind == "mug":
            self.ellipse("#556A79", x + 30, y - 10, x + 90, y + 65)
            self.ellipse("#DCCEBB", x + 43, y + 2, x + 77, y + 53)
            self.rect(accent, x - 65, y - 24, x + 48, y + 89)
            self.ellipse("#A87961", x - 65, y - 46, x + 48, y - 2)
            self.line("#E9D9C4", 4, [x - 18, y - 65], [x - 24, y - 90], [x - 13, y - 108])
        elif kind == "book":
            self.poly(
                accent,
                [x - 115, y - 72],
                [x - 8, y - 98],
                [x + 8, y - 76],
                [x + 111, y - 100],
                [x + 111, y + 89],
                [x + 9, y + 112],
                [x - 9, y + 100],
                [x - 115, y + 121],
            )
            self.poly("#EDE0CE", [x - 102, y - 61], [x - 7, y - 81], [x - 7, y + 90], [x - 102, y + 111])
            self.poly("#F7EBD3", [x + 8, y - 65], [x + 99, y - 87], [x + 99, y + 74], [x + 8, y + 101])
            for dy in (-34, -4, 26):
                self.line("#B5B6A8", 3, [x - 91, y + dy], [x - 18, y + dy - 10])
                self.line("#B5B6A8", 3, [x + 20, y + dy - 10], [x + 88, y + dy - 23])
        else:
            self.rect("#C99372", x - 96, y - 12, x + 96, y + 101)
            self.ellipse(accent, x - 96, y - 55, x + 96, y + 25)
            self.rect("#F2DDB8", x - 96, y + 36, x + 96, y + 49)
            self.rect("#EED08A", x - 9, y - 110, x + 9, y - 7)
            self.ellipse("#E8A45F", x - 16, y - 145, x + 16, y - 108)


def _scene(canvas, scene, rng):
    if scene in ("night", "sunset", "sea"):
        if scene == "night":
            canvas.ellipse("#F6DFB5", 758, 65, 859, 190)
            canvas.ellipse(canvas.background, 739, 46, 831, 164)
            for _ in range(6):
                x, y = rng.randrange(70, 710), rng.randrange(45, 330)
                canvas.ellipse("#D9CBB4", x, y, x + 5, y + 6)
        elif scene == "sunset":
            canvas.ellipse("#F7D895", 730, 140, 845, 278)
        else:
            canvas.ellipse("#F6DA98", 770, 77, 860, 183)
        canvas.rect("#46798C", 0, 440, 1000, 750)
        canvas.poly(
            "#365C72",
            [0, 447],
            [128, 405],
            [237, 439],
            [330, 402],
            [490, 451],
            [659, 426],
            [840, 445],
            [1000, 423],
            [1000, 478],
            [0, 478],
        )
        for _ in range(4):
            x, y = rng.randrange(45, 850), rng.randrange(510, 640)
            canvas.line("#A0C4C6", 5, [x, y], [min(x + 125, 995), y])
        canvas.poly(
            "#304D59",
            [0, 752],
            [160, 698],
            [360, 728],
            [590, 704],
            [793, 733],
            [1000, 672],
            [1000, 1000],
            [0, 1000],
        )
    elif scene == "park":
        canvas.rect("#92B69A", 0, 440, 1000, 1000)
        for x in (153, 843):
            canvas.rect("#6D7561", x - 18, 270, x + 18, 600)
            canvas.ellipse("#659579", x - 102, 148, x + 102, 398)
        canvas.poly("#D1C5A0", [370, 1000], [455, 530], [540, 530], [750, 1000])
    else:
        canvas.rect("#C8BCA9", 0, 650, 1000, 1000)
        if scene == "room":
            canvas.rect("#E4CBA5", 670, 95, 901, 390)
            canvas.rect("#86AEB8", 688, 115, 883, 370)
            canvas.line("#E4CBA5", 8, [785, 115], [785, 370])
            canvas.rect("#A58D78", 0, 700, 1000, 731)


def compose_picture(spec: CanvasComposition, *, request: str="", reason: str="agent_canvas_tool") -> CreativePicture:
    rng=random.Random(int.from_bytes(hashlib.sha256((request or spec.model_dump_json()).encode()).digest()[:8],"big"))
    if isinstance(spec,GeometryComposition):
        canvas=Canvas("#F3EBDC")
        for i,shape in enumerate(spec.shapes):
            x = 500 if len(spec.shapes) == 1 else 300 + i * 400
            y = 480
            color = shape.color
            if shape.kind == "circle":
                canvas.ellipse(color, x - 130, y - 130, x + 130, y + 130)
            elif shape.kind == "triangle":
                canvas.poly(color, [x, y - 145], [x - 145, y + 130], [x + 145, y + 130])
            elif shape.kind=="heart":
                canvas.ellipse(color, x - 100, y - 92, x + 3, y + 18)
                canvas.ellipse(color, x - 3, y - 92, x + 100, y + 18)
                canvas.poly(color, [x - 100, y - 16], [x + 100, y - 16], [x, y + 122])
            else:
                h = 130 if shape.kind == "square" else 95
                canvas.rect(color, x - 130, y - h, x + 130, y + h)
        if spec.arrow:
            canvas.line("#536674", 7, [450, 480], [550, 480])
            canvas.poly("#536674", [550, 480], [527, 462], [527, 498])
        prompt="Illustration of the requested simple geometric shapes and colors."
    else:
        subject,obj=spec.subject,spec.object
        scene=spec.setting or ("night" if subject=="pair" else "room" if obj else "studio")
        backgrounds={"night":"#203952","sunset":"#CB9084","sea":"#A0C8D7","park":"#D7E4D5","room":"#E7D6BC","studio":"#D8E0DF"}
        canvas = Canvas(backgrounds[scene])
        _scene(canvas, scene, rng)
        if subject=="pair":
            canvas.rect("#A68064",235,690,765,735)
            canvas.line("#27384F", 8, [290, 735], [281, 812])
            canvas.line("#27384F", 8, [710, 735], [721, 812])
            canvas.sticker(406, 590, "whale", spec.accent)
            canvas.sticker(618, 579, "human", "#455B75")
        elif subject:
            canvas.sticker(500, 490, subject, spec.accent)
        if obj:
            canvas.object(
                obj,
                550 if subject == "pair" else (740 if subject else 500),
                650 if subject else 425,
                spec.accent,
            )
        prompt=f"Simple original illustration: {subject or obj or 'landscape'} in {scene}; recognizable silhouettes, clear proportions, no invented real-world likeness."
    picture=CreativePicture(prompt=prompt,variant="q",kind="scene",
       drawing={"width":640,"height":512,"background":canvas.background,"strokes":canvas.strokes})
    picture._planning_origin="procedural"
    picture._planning_reason=reason
    return picture


def procedural_picture(request: str, *, reason: str) -> CreativePicture | None:
    text = " ".join(request.split())
    if not text or _UNSUPPORTED.search(text) or _NEGATED.search(text):
        return None
    # Shape-only diagrams are intentionally limited to explicit one/two geometry primitives.
    shape_matches = list(_SHAPE.finditer(text)) or list(_EN_SHAPE.finditer(text))
    subjects = [kind for kind, pat in _SUBJECTS if re.search(pat, text, re.I)]
    objects = [kind for kind, pat in _OBJECTS if re.search(pat, text, re.I)]
    subject = subjects[0] if subjects else None
    obj = objects[0] if objects else None
    scene = next((kind for kind, pat in _SCENES if re.search(pat, text, re.I)), None)
    if not (subject or obj or scene or shape_matches):
        return None
    # Do not claim a generic landscape for a request whose explicit subject
    # is outside the local vocabulary, or discard distinct requested objects.
    if (
        len(objects) > 1
        or (len(subjects) > 1 and subject != "pair")
        or (subject == "pair" and "cat" in subjects)
    ):
        return None
    if (
        scene
        and not (subject or obj or shape_matches)
        and re.search(r"一(?:只|条|位|艘|匹|头|辆|架)|(?:a|an|the)\s+(?:[a-z]+)\s+(?:in|at|on)\b", text, re.I)
    ):
        return None
    if (subject or obj or scene) and shape_matches:
        return None
    if not scene and re.search(r"在.{1,10}(?:里|中|旁|前|边|上)", text) and subject != "pair":
        return None
    if shape_matches and not (subject or obj or scene):
        if len(shape_matches) > 2:
            return None
        shapes=[]
        for i,m in enumerate(shape_matches):
            color=_COLORS.get((m[1] or "").lower(),("#5E90B7","#D68C78")[i])
            name=m[2].lower()
            kind=({"圆形":"circle","圆圈":"circle","圆":"circle","三角形":"triangle","正方形":"square",
                   "方形":"square","矩形":"rectangle","爱心":"heart"}.get(name,name))
            shapes.append({"kind":kind,"color":color})
        spec=GeometryComposition(shapes=shapes,arrow=bool(len(shapes)==2 and re.search(r"箭头|arrow|指向",text,re.I)))
    else:
        color_match=re.search(r"(红|橙|黄|绿|青|蓝|紫|粉|白|黑)色",text)
        spec=SceneComposition(subject=subject,setting=scene,object=obj,
             accent=_COLORS.get(color_match[1] if color_match else "", "#659BCB"))
    return compose_picture(spec,request=text,reason=reason)
