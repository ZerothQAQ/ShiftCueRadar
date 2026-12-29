"""Read M:SS to MMM:SS on an anonymous 69 by 24 BGR Deadlock HUD clock tile.

This is a single-frame reader. The program that displays the result should
check continuity separately. There is no time prior or access to a replay.
"""
from itertools import product

import cv2
import numpy as np


# Low-resolution alpha estimates, on a scale of 0..9. These ten individual
# glyphs and colon are measured from the 21:10 to 21:19 section of R01.
# The in-game font has two digit advances and a two-pixel colon.
_INK = (
    "02540 39897 79069 88059 79079 28995 00200",
    "00430 28970 37970 00970 02972 49998 00000",
    "01540 39898 44079 00695 48953 89999 00000",
    "00550 09898 24488 00997 66079 38997 00200",
    "001530 008970 078970 595982 788996 000970 000000",
    "14443 59998 69550 68798 57079 28996 00200",
    "015500 399980 794561 898794 791096 289982 002100",
    "34444 89999 00394 19996 06962 06930 00000",
    "02540 59798 69678 39997 88069 59997 00200",
    "035500 697980 870595 599996 473694 189970 001000",
    "00 01 69 34 35 69 00",
)
_GLYPHS = tuple(np.array([list(line) for line in s.split()],dtype='f')/9 for s in _INK)
_START, _END = 12,57
# One extra column on either side of the widest permitted layout.
_SHIFT = 2


def _layouts():
    rows = []
    for digits in (3,4,5):
        for widths in product((5,6),repeat=digits):
            for shift in range(-_SHIFT,_SHIFT+1):
                x = 35 - (sum(widths)+3)//2 - _START + shift
                row = [(0,0)]*(5-digits)
                for j,width in enumerate(widths):
                    if j == digits-2:
                        row.append((x,3))
                        x+=2
                    row.append((x,width-4))
                    x+=width
                rows.append(row)
    return np.array(rows,dtype=np.int32).transpose(2,0,1)


_X, _GROUP = _layouts()
_LEFT = np.where(_GROUP != 0, _X, _END).min(1)
_RIGHT = _X[:,-1] + _GROUP[:,-1] + 4
_FONTS = []
for _w in (5,6,2):
    _ids = np.array([i for i,a in enumerate(_GLYPHS) if a.shape[1]==_w])
    _font = np.stack([_GLYPHS[i] for i in _ids])
    _FONTS.append((_w,_ids,_font,(_font**2).sum((1,2))))


def _match(tile):
    """Score every legal placement using the ink explained by each glyph."""
    bands,_,columns=tile.shape
    shape=(bands,columns,4)
    saving=np.zeros(shape,dtype='f')
    symbol=np.zeros(shape,dtype=np.uint8)
    error=np.zeros(shape,dtype='f')
    gap=np.full(shape,100,dtype='f')
    for g,(width,ids,templates,norm) in enumerate(_FONTS,1):
        strips=np.lib.stride_tricks.sliding_window_view(tile,(7,width),axis=(1,2))[:,0]
        # Improvement in squared reconstruction error over leaving pixels blank.
        scores=2*np.einsum('bxij,kij->bxk',strips,templates)-norm
        end=scores.shape[1]
        winners=scores.argmax(2)
        best=scores.max(2)
        saving[:,:end,g]=best
        symbol[:,:end,g]=ids[winners]
        error[:,:end,g]=((strips*strips).sum((2,3))-best)/(7*width)
        if len(ids)>1:
            gap[:,:end,g]=best-np.partition(scores,-2,axis=2)[:,:,-2]
    improvements=saving[:,_X,_GROUP].sum(2)
    # Every layout competes against the same full-image background baseline.
    # Subtracting the explained energy penalizes extra or missing digits.
    band,row=np.unravel_index(improvements.argmax(),improvements.shape)
    ix=(band,_X[row],_GROUP[row])
    digits=symbol[ix]
    if error[ix].max()>.039 or gap[ix].min()<.18:
        return None
    runner=np.partition(improvements.ravel(),-2)[-2]
    if improvements[band,row]-runner < .22:
        return None
    # Reject an unmatched sign (negative countdown) or neighbouring text
    # instead of interpreting the numeric suffix as a live clock.
    outside=tile[band]
    if (digits[4]>5 or np.count_nonzero(outside[:,:_LEFT[row]]>.56)>1
            or np.count_nonzero(outside[:,_RIGHT[row]:]>.56)>1):
        return None
    return (100*int(digits[0])+10*int(digits[1])+int(digits[2]))*60+10*int(digits[4])+int(digits[5])


def _read_native(bgr):
    # The bar is translucent. Estimate its changing brightness per column
    # rather than binarizing all scenes at one global threshold.
    im=bgr[:,_START:_END].mean(axis=2,dtype=np.float32)
    background=(im[3:6].mean(0)+im[17:20].mean(0))*.5
    patch=im[6:17]
    peak=np.partition(patch.ravel(),-12)[-12]
    if peak-background.mean()<48:
        return None
    ink=np.clip((patch-background)/np.maximum(peak-background,34.),0,1)
    if not 25 <= np.count_nonzero(ink>.5) <= 146:
        return None
    bands=np.lib.stride_tricks.sliding_window_view(ink,7,axis=0).transpose(0,2,1)
    return _match(bands)


# Some window sizes retain a larger, slightly lower HUD clock after the
# client area is scaled to 720p. Keep the original clock template and its
# ambiguity checks. Only the sampling grid changes, never the map crop.
_SCALED_GRIDS = tuple(
    np.meshgrid((np.arange(69, dtype='f')-34)*1.12+34+dx,
                (np.arange(24, dtype='f')-11)*1.12+11+1.5)
    for dx in (-.75, -.5, -.25, 0., .25, .5, .75)
)


def read_clock(bgr):
    """Return one confident reading. The caller still verifies advancing seconds."""
    if not isinstance(bgr,np.ndarray) or bgr.shape!=(24,69,3) or bgr.dtype!=np.uint8:
        return None
    tick = _read_native(bgr)
    if tick is not None:
        return tick
    # No retry for a flat HUD strip or a crop with no lower digit strokes.
    bottom = bgr[14:17, _START:_END].mean(axis=2, dtype=np.float32)
    if np.count_nonzero(bottom > np.median(bgr[17:20, _START:_END]) + 48) < 5:
        return None
    votes = 0
    for x, y in _SCALED_GRIDS:
        sample = cv2.remap(bgr, x, y, cv2.INTER_CUBIC)
        candidate = _read_native(sample)
        if candidate is None:
            continue
        if tick is not None and candidate != tick:
            return None
        tick = candidate
        votes += 1
    return tick if votes >= 2 else None
