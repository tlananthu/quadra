#include "MainWindow.h"
#include <QApplication>
#include <QDir>
#include <QStandardPaths>

int main(int argc, char* argv[]) {
    QApplication app(argc, argv);
    QString dataDir = QDir::homePath() + "/Documents/PhotoShelf_Data";
    for (int i = 1; i < argc; ++i) {
        QString arg = QString::fromLocal8Bit(argv[i]);
        if (arg == "--data-dir" && i + 1 < argc) {
            dataDir = QString::fromLocal8Bit(argv[++i]);
        }
    }
    ps::MainWindow win(dataDir);
    win.show();
    return app.exec();
}
