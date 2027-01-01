#pragma once
#include <QString>
#include <QStringList>
#include <QVector>
#include <cstdint>

namespace ps {

inline constexpr const char* APP_VERSION = "v58 C++ (Core)";
inline constexpr const char* HIDDEN_ALBUM_ID = "sys_hidden";
inline constexpr const char* UNNAMED_GROUP_PID = "__unnamed_group__";

struct RootInfo {
    QString rootId;
    QString name;
    QString path;
    bool connected = false;
};

struct FileRecord {
    QString id;
    QString rootId;
    QString relPath;
    QString name;
    QString folder;
    QString ext;
    QString type; // image, video, pdf
    qint64 size = 0;
    qint64 dateTaken = 0;
    QString camera;
    int width = 0;
    int height = 0;
    bool trashed = false;
    bool fav = false;
    bool hidden = false;
    QString placeCity;
    QString placeState;
    QString placeCountry;
    QString notes;
    QStringList tags;
    QStringList albums;
    int yr = 0;
    int mmdd = 0;
};

struct AlbumInfo {
    QString albumId;
    QString name;
    int count = 0;
};

struct PersonInfo {
    QString personId;
    QString name;
    QString coverFaceId;
    bool ignored = false;
    int faceCount = 0;
};

struct LibraryCounts {
    int active = 0;
    int trashed = 0;
    int fav = 0;
    int documents = 0;
    int places = 0;
    int people = 0;
    int albums = 0;
    int tags = 0;
};

} // namespace ps
