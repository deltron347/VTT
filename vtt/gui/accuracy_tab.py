"""Accuracy tab: read a reference sentence, transcribe, compare models, keep WER history."""
import dataclasses
import html

from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from vtt import sentences, wer

COLUMNS = ("Model", "WER %", "Seconds", "Transcript")


def transcript_html(reference: str, hypothesis: str) -> str:
    parts = []
    for word, tag in wer.diff_words(reference, hypothesis):
        w = html.escape(word)
        if tag == "equal":
            parts.append(w)
        elif tag == "delete":
            parts.append(f'<s style="color:#d93025">{w}</s>')
        else:
            parts.append(f'<span style="color:#d93025">{w}</span>')
    return " ".join(parts)


class AccuracyTab(QWidget):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self.index = 0
        self.last_audio = None
        self._recording = False

        self.reference = QLabel()
        self.reference.setWordWrap(True)
        self.reference.setStyleSheet("font-size: 15pt;")
        self.next_btn = QPushButton("Next sentence")
        self.record_btn = QPushButton("RECORD")
        self.compare_btn = QPushButton("Compare all downloaded models")
        self.compare_btn.setEnabled(False)
        self.use_btn = QPushButton("Use this model")
        self.info = QLabel("Hold the push-to-talk key or press RECORD, then read the sentence.")
        self.info.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.averages = QLabel("")
        self.averages.setWordWrap(True)

        top = QHBoxLayout()
        top.addWidget(self.record_btn)
        top.addWidget(self.next_btn)
        top.addWidget(self.compare_btn)
        top.addStretch(1)
        top.addWidget(self.use_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(self.reference)
        lay.addLayout(top)
        lay.addWidget(self.info)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.averages)

        self.next_btn.clicked.connect(self.next_sentence)
        self.record_btn.clicked.connect(self.toggle_record)
        self.compare_btn.clicked.connect(self.compare)
        self.use_btn.clicked.connect(self.use_model)
        controller.state_changed.connect(self._state_changed)
        controller.accuracy_ptt_sink = self.on_result
        self._show_sentence()
        self.update_averages()

    def ref_text(self) -> str:
        return sentences.sentence(self.index)

    def _show_sentence(self) -> None:
        self.reference.setText(self.ref_text())

    def next_sentence(self) -> None:
        self.index += 1
        self._show_sentence()

    def toggle_record(self) -> None:
        if not self._recording:
            self.c.accuracy_sink = self.on_result
            self.c.on_ptt("start")
            if self.c.state != "recording":
                self.c.accuracy_sink = None
                self.info.setText(self.c.last_message or "Could not start recording.")
                return
            self._recording = True
            self.record_btn.setText("STOP")
        else:
            self._recording = False
            self.record_btn.setText("RECORD")
            self.c.on_ptt("stop")
            if self.c.state != "transcribing":
                self.c.accuracy_sink = None

    def _state_changed(self, state: str) -> None:
        if state == "error":
            if self.c.accuracy_sink == self.on_result:
                self.c.accuracy_sink = None
            if self._recording:
                self._recording = False
                self.record_btn.setText("RECORD")
            self.info.setText(self.c.last_message)

    def on_result(self, result, audio) -> None:
        if self.c.accuracy_sink == self.on_result:
            self.c.accuracy_sink = None
        self.last_audio = audio
        self.compare_btn.setEnabled(True)
        self.add_row(result)

    def add_row(self, result) -> None:
        ref = self.ref_text()
        w = self.c.record_accuracy(ref, result)
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(result.model))
        self.table.setItem(r, 1, QTableWidgetItem(f"{w * 100:.1f}"))
        self.table.setItem(r, 2, QTableWidgetItem(f"{result.seconds:.2f}"))
        label = QLabel(transcript_html(ref, result.text))
        label.setWordWrap(True)
        self.table.setCellWidget(r, 3, label)
        self.table.resizeRowToContents(r)
        self.update_averages()

    def _compare_row(self, result) -> None:
        if isinstance(result, Exception):
            self.info.setText(f"Compare: {result}")
            return
        self.add_row(result)

    def compare(self) -> None:
        if self.last_audio is None:
            return
        names = self.c.downloaded_models()
        if not names:
            self.info.setText("No downloaded models: download one in Settings.")
            return
        self.compare_btn.setEnabled(False)
        self.info.setText(f"Comparing {len(names)} models…")
        self.c.compare(self.last_audio, names, self._compare_row, self._compare_done)

    def _compare_done(self) -> None:
        self.compare_btn.setEnabled(True)
        self.info.setText("Compare finished.")

    def update_averages(self) -> None:
        avg = self.c.accuracy_averages()
        if not avg:
            self.averages.setText("Averages: no runs yet.")
            return
        parts = [f"{m}: {a['wer'] * 100:.1f}% WER, {a['seconds']:.2f} s ({a['runs']} runs)"
                 for m, a in sorted(avg.items())]
        self.averages.setText("Averages: " + "; ".join(parts))

    def use_model(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self.info.setText("Select a row first.")
            return
        model = self.table.item(rows[0].row(), 0).text()
        if model != self.c.cfg.model:
            self.c.apply_config(dataclasses.replace(self.c.cfg, model=model))
        self.info.setText(f"Using {model}.")
