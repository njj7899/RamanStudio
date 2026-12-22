"""Exercise update consent, the Settings button and release filtering without a network."""
import json
from PySide6.QtCore import QTimer, QObject, Signal
from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton, QMessageBox
from PySide6.QtNetwork import QNetworkReply
from desktop_qt.preferences import configure
from desktop_qt.updates import enabled
from tests_desktop.test_modules import viewer


def test_check_settings(viewer,monkeypatch):
    w=viewer
    calls=[]
    class Response(QObject):
        finished=Signal()
        def error(self):
            return QNetworkReply.NoError
        def readAll(self):
            return json.dumps([dict(tag_name="v0.1.1",assets=[dict(name="RamanStudio-v0.1.1-Windows-x64.zip",state="uploaded")])]).encode()
    class Feed:
        def get(self,req):
            calls.append(req.url().toString())
            response=Response(w)
            QTimer.singleShot(0,response.finished.emit)
            return response
    w.update_manager=Feed()
    messages=[]
    monkeypatch.setattr(QMessageBox,"information",lambda parent,title,msg:messages.append(msg))
    def cycle(current,desired,confirm,manual=False):
        def operate():
            d=QApplication.activeModalWidget()
            start=next(x for x in d.findChildren(QCheckBox) if "GitHub" in x.text())
            assert start.isChecked()==current
            start.setChecked(desired)
            if manual:
                next(x for x in d.findChildren(QPushButton) if x.text()=="立即檢查更新").click()
            QTimer.singleShot(120,d.accept if confirm else d.reject)
        QTimer.singleShot(50,operate)
        configure(w)
    assert not enabled(w)
    cycle(False,True,False)
    assert not enabled(w)
    cycle(False,True,True,True)
    assert enabled(w) and len(messages)==1 and messages[0]=="已是最新版本 v0.1.1"
    cycle(True,False,True)
    assert not enabled(w)
    assert calls==["https://api.github.com/repos/njj7899/RamanStudio/releases?per_page=100"]


def test_install_consent(viewer,monkeypatch):
    import sys
    from desktop_qt import updater,updates
    from PySide6.QtTest import QTest
    w=viewer
    calls=[]
    class Response(QObject):
        finished=Signal()
        def error(self):
            return QNetworkReply.NoError
        def readAll(self):
            return json.dumps([dict(tag_name="v0.2.0",assets=[dict(
                name="RamanStudio-v0.2.0-Windows-x64.zip",state="uploaded")])]).encode()
    class Feed:
        def get(self,req):
            response=Response(w)
            QTimer.singleShot(0,response.finished.emit)
            return response
    w.update_manager=Feed()
    monkeypatch.setattr(sys,"frozen",True,raising=False)
    monkeypatch.setattr(updater,"install",lambda window,tag,asset:calls.append(tag))
    for answer in (QMessageBox.No,QMessageBox.Yes):
        def click():
            d=QApplication.activeModalWidget()
            assert d.defaultButton()==d.button(QMessageBox.No)
            d.button(answer).click()
        def start():
            d=QApplication.activeModalWidget()
            next(x for x in d.findChildren(QPushButton) if x.text()=="立即檢查更新").click()
            QTimer.singleShot(60,click)
            if answer==QMessageBox.No:
                QTimer.singleShot(120,d.reject)
        QTimer.singleShot(30,start)
        configure(w)
        QTest.qWait(50)
        assert calls==([] if answer==QMessageBox.No else ["v0.2.0"])
