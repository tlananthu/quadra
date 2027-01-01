#pragma once
#include "Database.h"
#include "InlineViewer.h"
#include "PhotoGridWidget.h"
#include "ThumbCache.h"
#include <QLineEdit>
#include <QListWidget>
#include <QMainWindow>
#include <QStackedWidget>

namespace ps {

class MainWindow : public QMainWindow {
    Q_OBJECT
public:
    explicit MainWindow(const QString& dataDir, QWidget* parent = nullptr);

private:
    void buildUi();
    void refreshNav();
    void loadView(const QString& viewKey);
    void onAddFolder();
    void onScanAll();

    Database m_db;
    ThumbCache* m_thumbCache = nullptr;
    QHash<QString, RootInfo> m_roots;
    QString m_currentView = "timeline";
    QString m_groupBy = "month";

    QLineEdit* m_search = nullptr;
    QListWidget* m_nav = nullptr;
    QStackedWidget* m_stack = nullptr;
    PhotoGridWidget* m_grid = nullptr;
    InlineViewer* m_viewer = nullptr;
};

} // namespace ps
