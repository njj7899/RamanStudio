"""The requested frame and sampled data limits have distinct meanings."""
import math
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget,QHBoxLayout,QLineEdit,QCheckBox,QLabel
from .window import button


class Frame(QWidget):
    def __init__(self,chart,crop):
        super().__init__()
        self.chart=chart
        self.crop=crop
        self.explicit_crop=False
        crop.clicked.connect(lambda *_:setattr(self,"explicit_crop",True))
        self.inputs=[]
        self.busy=False
        bar=QHBoxLayout(self)
        bar.setContentsMargins(0,0,0,0)
        bar.setSpacing(5)
        for title in ("X 下限","X 上限","Y 下限","Y 上限"):
            field=QLineEdit()
            field.setAccessibleName(title)
            field.setMinimumWidth(50)
            field.setObjectName(("xmin","xmax","ymin","ymax")[len(self.inputs)])
            field.setToolTip(title)
            if title.endswith("下限"):
                bar.addWidget(QLabel(title[0]))
            else:
                bar.addWidget(QLabel("–"))
            bar.addWidget(field,1)
            self.inputs.append(field)
            field.returnPressed.connect(self.apply)
        self.auto=QCheckBox("自動 Y")
        bar.addWidget(self.auto)
        self.auto.toggled.connect(self.toggle)
        button(bar,"套用",self.apply)
        chart.plot.getViewBox().sigRangeChanged.connect(self.refresh)
        self.refresh()

    def toggle(self,on):
        for field in self.inputs[2:]:
            field.setEnabled(not on)
        self.apply()

    def refresh(self,*_):
        if not self.busy:
            for field,value in zip(self.inputs,sum(self.chart.bounds(),())):
                field.setText(str(float(value)))
                field.setModified(False)
                field.setStyleSheet("")

    def apply(self,*_):
        try:
            vals=[float(f.text()) for f in self.inputs]
            if not all(math.isfinite(v) and abs(v)<1e100 for v in vals) or vals[0]>=vals[1] or vals[2]>=vals[3]:
                raise ValueError
        except ValueError:
            self.chart.hint.setText("請填入有限數值，下限必須小於上限")
            for f in self.inputs:
                f.setStyleSheet("border:1px solid #b74226")
            return False
        if hasattr(self,"before_change") and tuple(vals)!=sum(self.chart.bounds(),()):
            self.before_change()
        self.busy=True
        try:
            if any(f.isModified() for f in self.inputs[:2]) or tuple(vals[:2])!=self.chart.bounds()[0]:
                if not self.explicit_crop:
                    self.crop.setChecked(True)
            self.chart.plot.setRange(xRange=vals[:2],yRange=vals[2:],padding=0)
            if self.auto.isChecked():
                self.chart.fit_y()
        finally:
            self.busy=False
        self.refresh()
        self.chart.hint.setText("已套用顯示範圍，分析資料不變")
        return True

    def commit(self):
        if any(f.isModified() or f.text()!=str(float(v)) for f,v in zip(self.inputs,sum(self.chart.bounds(),()))):
            if not self.apply():
                raise ValueError("請修正座標上下限")
        return self.chart.bounds()

