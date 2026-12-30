"""Daily coffee shortcut helpers for the opt-in three-cup route.

Only the fifth daily lesson (大胆的新尝试 / OCR may omit 的) is selected by
reading the left lesson list and the lesson title.  A click is allowed only
when both positions are uniquely recognized on two consecutive frames.
"""
from dataclasses import dataclass


THREE_TARGET=3
FIVE_TARGET=5
THREE_COST=15
THREE_LESSON='大胆的新尝试'
THREE_LESSON_NAMES=('大胆的新尝试','大胆新尝试')
# Read the fifth row and the heading, never a matching lesson name
# in a help message, another row, or a background window.
LESSON_LIST_BOX=(32,404,306,482)
LESSON_TITLE_BOX=(350,133,696,202)


def _text(value):
    return ''.join(value.split()) if isinstance(value,str) else ''


def is_three_lesson(value):
    """Accept the exact title and the OCR reading that drops 的."""
    return _text(value) in THREE_LESSON_NAMES


@dataclass(frozen=True)
class LessonView:
    """Unique target positions in the list and outside the list (title)."""
    listed: tuple | None
    titled: tuple | None
    list_count: int
    title_count: int

    @property
    def selected(self):
        return self.listed is not None and self.titled is not None


def _inside(point,box):
    x,y=point
    left,top,right,bottom=box
    return left<=x<right and top<=y<bottom


def _words(reader,img,box):
    if reader is None:
        return []
    try:
        rows=reader.words(img,*box,.80,2.0)
    except TypeError:
        try:
            rows=reader.words(img,*box)
        except Exception:
            return []
    except Exception:
        return []
    if not isinstance(rows,(list,tuple)):return []
    out=[]
    for row in rows:
        try:
            text,x,y=row[0],row[1],row[2]
        except Exception:
            continue
        if not isinstance(text,str):
            continue
        try:
            point=(int(x),int(y))
        except Exception:
            continue
        if _inside(point,box):
            out.append((text,point[0],point[1]))
    return out


def _unique(points):
    return points[0] if len(points)==1 else None


def lesson_view(reader,img):
    """Read the fifth lesson name in the left list and its title area."""
    if img is None or reader is None:
        return LessonView(None,None,0,0)
    list_words=_words(reader,img,LESSON_LIST_BOX)
    listed=[(x,y) for text,x,y in list_words if is_three_lesson(text)]
    heading=_words(reader,img,LESSON_TITLE_BOX) if len(listed)==1 else ()
    titled=[(x,y) for text,x,y in heading if is_three_lesson(text)]
    return LessonView(_unique(listed),_unique(titled),len(listed),len(titled))


def three_lesson_selected(reader,img):
    view=lesson_view(reader,img)
    return view.selected
