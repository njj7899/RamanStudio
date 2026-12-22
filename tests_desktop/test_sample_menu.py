"""Dispatch a real Qt viewport context event, including when the list is scrolled."""
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu
from tests_desktop.test_cut import lab, idle


def choose(w, index, title):
    items=w.samples
    pos=items.visualItemRect(items.item(index)).center()
    pos.setX(min(pos.x(),items.viewport().width()-5))
    assert items.itemAt(pos) is items.item(index)
    seen=[]
    def click():
        menu=QApplication.activePopupWidget()
        if not isinstance(menu,QMenu):
            return
        for action in menu.actions():
            if action.text().split("\t")[0]==title:
                seen.append(items.currentRow())
                QTest.mouseClick(menu,Qt.LeftButton,pos=menu.actionGeometry(action).center())
                return
        menu.close()
    QTimer.singleShot(20,click)
    viewport=items.viewport()
    event=QContextMenuEvent(QContextMenuEvent.Mouse,pos,viewport.mapToGlobal(pos))
    QApplication.sendEvent(viewport,event)
    idle(w)
    assert seen==[index]


def test_menu_branches_clicked_row(lab):
    w=lab
    w.samples.setCurrentRow(0)
    choose(w,1,"建立分支")
    assert w.parents=={2:1} and w.targets()==[2]
    assert w.visible_ids()==[0,1,2]
    choose(w,2,"建立分支")
    assert w.parents[3]==2 and w.targets()==[3]


def test_menu_hidden_and_empty(lab):
    w=lab
    choose(w,1,"隱藏曲線")
    assert w.visible_ids()==[0]
    choose(w,1,"建立分支")
    assert w.parents=={2:1} and w.visible_ids()==[0,2]
    choose(w,1,"顯示曲線")
    assert w.visible_ids()==[0,1,2]
    w.sample_menu(QPoint(-1,-1))
    assert len(w.records)==3


def test_scrolled_row_and_rename(lab,monkeypatch):
    w=lab
    w.samples.setFixedHeight(65)
    for _ in range(4):
        w.branch()
    w.samples.setCurrentRow(0)
    w.samples.scrollToBottom()
    idle(w)
    assert w.samples.verticalScrollBar().value()>0
    edits=[]
    monkeypatch.setattr(w,"edit",lambda:edits.append(w.samples.currentRow()))
    choose(w,5,"名稱與顏色…")
    assert edits==[5]
    choose(w,5,"建立分支")
    assert w.parents[6]==5
