"""Draw only the plot and its visible legend, without application controls."""
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen


def plot_image(plot, shot):
    plot.viewport().repaint()
    scene = plot.scene()
    src = plot.mapToScene(plot.viewport().rect()).boundingRect()
    labels = [(t.color, t.label()) for t in shot.traces]
    if shot.mode == "baseline":
        labels.append(("#c34914", "估計基線"))
    width = 1620
    height = max(860, min(1650, int(width * src.height() / src.width())))
    image = QImage(2200, max(height+140, 156+len(labels)*45), QImage.Format_RGB32)
    if image.isNull():
        raise MemoryError("圖片過大")
    image.fill(Qt.white)
    p = QPainter(image)
    try:
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.save()
        pens = []
        try:
            for item in plot.listDataItems():
                if not item.isVisible():
                    continue
                curve = item.curve
                pen = QPen(curve.opts["pen"])
                pens.append((curve, QPen(pen)))
                pen.setWidthF(3*pen.widthF())
                curve.setPen(pen)
                curve.setExportMode(True, {"antialias": True})
            scene.render(p, QRectF(24, 96, width, height), src, Qt.IgnoreAspectRatio)
        finally:
            for curve, old in pens:
                curve.setExportMode(False)
                curve.setPen(old)
            p.restore()
        from .annotations import draw_labels,shot_marks
        if shot_marks(shot):
            area=plot.getViewBox().sceneBoundingRect()
            sx,sy=width/src.width(),height/src.height()
            rect=QRectF(24+(area.x()-src.x())*sx,96+(area.y()-src.y())*sy,
                        area.width()*sx,area.height()*sy)
            draw_labels(p,rect,shot.bounds,shot_marks(shot),2.)
        font = QFont("Microsoft JhengHei UI")
        font.setPixelSize(34)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor("#14324c"))
        mode = {"baseline":"原始光譜與基線", "raw":"原始光譜（目前視野）", "preview":"光譜比較（目前視野）",
                "full":"完整原始光譜（未切割）"}[shot.mode]
        unit = "相對強度" if shot.unit == "relative" else "counts"
        if any((t.details or {}).get("offset") for t in shot.traces):
            unit += " + Y 位移"
        p.drawText(80, 62, f"{mode}    /    {unit}")
        font.setBold(False)
        font.setPixelSize(25)
        p.setFont(font)
        for j, (color, name) in enumerate(labels):
            y = 144 + 45*j
            pen = QPen(QColor(color), 5)
            if shot.mode == "baseline" and j == 1:
                pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.drawLine(1680, y, 1740, y)
            p.setPen(QColor("#14324c"))
            p.drawText(1760, y+9, p.fontMetrics().elidedText(name, Qt.ElideMiddle, 416))
    finally:
        p.end()
    return image
