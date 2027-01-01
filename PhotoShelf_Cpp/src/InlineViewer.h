#pragma once
#include "Models.h"
#include <QHash>
#include <QLabel>
#include <QPixmap>
#include <QWidget>

namespace ps {

class InlineViewer : public QWidget {
    Q_OBJECT
public:
    explicit InlineViewer(const QHash<QString, RootInfo>* roots, QWidget* parent = nullptr);
    void openItems(const QVector<FileRecord>& items, int startIdx);

signals:
    void backRequested();

protected:
    void resizeEvent(QResizeEvent* e) override;
    void keyPressEvent(QKeyEvent* e) override;

private:
    void loadCurrent();
    void renderPixmap();
    void step(int delta);

    const QHash<QString, RootInfo>* m_roots;
    QVector<FileRecord> m_items;
    int m_idx = 0;
    QLabel* m_title = nullptr;
    QLabel* m_imgLabel = nullptr;
    QPixmap m_origPm;
};

} // namespace ps
