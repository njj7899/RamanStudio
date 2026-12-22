"""Defaults apply only to future imports. A project owns a frozen copy."""
import json
from PySide6.QtWidgets import (QDialog,QDialogButtonBox,QTabWidget,QFormLayout,QWidget,
    QComboBox,QSpinBox,QDoubleSpinBox,QLabel,QVBoxLayout,QPushButton,QFileDialog,QMessageBox)
from application.preview import Recipe

GROUPS={
"匯入":[("negative","負 Raman shift",["排除（沿用舊版）","保留"]),
("intensity","負強度",["保留","排除","歸零"]),("zero","原始零強度",["保留","排除"]),
("duplicates","重複 X",["平均","取第一筆","取最後一筆"]),("finite","非有限數值",["排除","停止該檔"]),
("exposure","缺少曝光時間時（秒）",(2.,.000001,1e6,6)),("acc","缺少累積次數時",(20,1,1000000))],
"新樣品":[("lam","AsLS λ",(Recipe().lam,1.,1e14,0)),("p","AsLS p",(Recipe().p,.000001,.999999,6)),
("clip","扣背景後負強度",["保留","歸零"]),("window","平滑視窗（奇數）",(11,3,999))],
"尋峰與標點":[("prominence_fraction","突出度比例",(.0005,0,1,6)),("height_fraction","高度比例",(.01,0,1,6)),
("minimum_distance_cm","最小距離 cm⁻¹",(20.,.01,1e5,2)),("max_label_peaks","最多標示",(8,1,100))],
"製圖":[("width","寬度 mm",(160,50,420)),("height","高度 mm",(100,40,420)),
("dpi","解析度 DPI",["300","150","600","1200"]),("digits","標註座標有效位數",(7,3,15)),("repeat","放置標註後",["返回選取","繼續放置"])],
"工作區":[("delay","草稿儲存延遲（毫秒）",(1200,500,60000)),("expand","匯入樣品",["收合處理歷程","展開處理歷程"])]}
FIELDS={k:(name,v) for group in GROUPS.values() for k,name,v in group}
DEFAULT={k:0 if isinstance(v,list) else v[0] for k,(_,v) in FIELDS.items()}

def checked(data):
    result=DEFAULT.copy()
    for k,(_,v) in FIELDS.items():
        x=data.get(k,DEFAULT[k])
        if isinstance(v,list):
            ok=type(x)==int and 0<=x<len(v)
        else:
            ok=type(x) in (int,float) and v[1]<=x<=v[2] and (len(v)==4 or type(x)==int)
        if ok and (k!="window" or x%2):
            result[k]=x
    return result

def load(w):
    try:
        return checked(json.loads((w.root/"defaults.json").read_text(encoding="utf8")))
    except (OSError,ValueError,AttributeError):
        return DEFAULT.copy()

def configure(w):
    if w.pending or w.job or w.writing:
        raise ValueError("請等候目前工作完成")
    d=QDialog(w)
    d.setObjectName("ramanSettings")
    d.setWindowTitle("設定")
    layout=QVBoxLayout(d)
    scope=QComboBox()
    scope.addItems(["本專案","軟體預設（下次新專案）","本專案及軟體預設"])
    layout.addWidget(scope)
    tabs=QTabWidget()
    layout.addWidget(tabs)
    fields={}
    for name,items in GROUPS.items():
        pane=QWidget()
        form=QFormLayout(pane)
        tabs.addTab(pane,name)
        for k,label,v in items:
            if isinstance(v,list):
                f=QComboBox()
                f.addItems(v)
            else:
                f=QSpinBox() if len(v)==3 else QDoubleSpinBox()
                if len(v)==4:
                    f.setDecimals(v[3])
                f.setRange(v[1],v[2])
            fields[k]=f
            form.addRow(label,f)
    layout.addWidget(QLabel("變更不會重算已載入的資料，也不覆蓋已套用的圖表樣式。\n專案保留來源檔。計算副本依 X 遞增整理。"))
    def populate(values):
        for k,f in fields.items():
            (f.setCurrentIndex if isinstance(f,QComboBox) else f.setValue)(values[k])
    scope.currentIndexChanged.connect(lambda i:populate(load(w) if i==1 else w.preferences))
    populate(w.preferences)
    from .updates import enabled
    from PySide6.QtWidgets import QCheckBox
    start=QCheckBox("啟動時向 GitHub 檢查正式版更新（預設關閉，安裝前會詢問）")
    start.setChecked(enabled(w))
    layout.addWidget(start)
    from .updates import check
    now=QPushButton("立即檢查更新")
    now.setAutoDefault(False)
    now.clicked.connect(lambda:check(w))
    layout.addWidget(now)
    reset=QPushButton("還原內建值")
    reset.clicked.connect(lambda:populate(DEFAULT))
    reset.clicked.connect(lambda:start.setChecked(False))
    layout.addWidget(reset)
    actions=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
    actions.accepted.connect(d.accept)
    actions.rejected.connect(d.reject)
    layout.addWidget(actions)
    while d.exec():
        data={k:f.currentIndex() if isinstance(f,QComboBox) else f.value() for k,f in fields.items()}
        if data["window"]%2==0:
            QMessageBox.warning(d,"平滑視窗","請輸入奇數")
            continue
        if start.isChecked()!=enabled(w):
            w.root.mkdir(parents=True,exist_ok=True)
            flag=w.root/"check-at-start"
            if start.isChecked():
                flag.touch()
            else:
                flag.unlink(missing_ok=True)
        if scope.currentIndex()!=0:
            w.root.mkdir(parents=True,exist_ok=True)
            temp=w.root/"defaults.tmp"
            temp.write_text(json.dumps(data),encoding="utf8")
            temp.replace(w.root/"defaults.json")
        if scope.currentIndex()!=1:
            w.preferences=data
            w.autosave.setInterval(data["delay"])
            w.changed()
        break

def source(w,i):
    s=w.records[i][0]
    info=[s.metadata.source_path,f"計算副本 {len(s.x_raw)} 點"]
    for k,v in s.import_options.items():
        if k in FIELDS:
            name,options=FIELDS[k]
            info.append(name+"　"+str(options[v] if isinstance(options,list) else v))
    info.extend(s.metadata.warning_messages)
    if not s.source_bytes:
        QMessageBox.information(w,"來源紀錄","\n".join(info+["未封存完整來源。需要原始檔才能取回匯入時排除的點。"]))
        return
    if QMessageBox.question(w,"來源紀錄","\n".join(info+["","另存完整儀器來源檔？"]),QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
        from pathlib import Path
        target,_=QFileDialog.getSaveFileName(w,"另存完整來源", "source"+Path(s.metadata.source_path).suffix)
        if target:
            with Path(target).open("xb") as f:
                f.write(s.source_bytes)
