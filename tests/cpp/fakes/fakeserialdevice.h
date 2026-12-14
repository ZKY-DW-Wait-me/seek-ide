#ifndef OPENMV_TEST_FAKESERIALDEVICE_H
#define OPENMV_TEST_FAKESERIALDEVICE_H

#include "openmvpluginserialport.h"

#include <QByteArray>
#include <QElapsedTimer>
#include <QList>
#include <QString>
#include <QThread>

#include <atomic>
#include <functional>
#include <memory>

namespace OpenMV {
namespace Internal {

struct FakeSerialDevicePlan
{
    // Called on the worker thread for every production write() (a command
    // header/payload). The handler schedules reply bytes on the device.
    std::function<void(const QByteArray &rawWrite, class FakeSerialDevice &device)> onWrite;

    // Simulates a blocking open (e.g. waitForConnected / driver open) that does
    // not observe cancellation. Used to prove the shutdown gate waits for the
    // thread instead of unloading plugin code.
    int openDelayMs = 0;
    // Atomic so a test callback on the GUI thread can make the next open fail
    // while the serial worker is between phases.
    std::atomic<bool> failOpen{false};
    // Fails the next N transport open() calls (consumed per call). Used to
    // simulate one full production open attempt failing (its baud fallback
    // performs two transport opens) while a later attempt succeeds.
    std::atomic<int> failNextOpenAttempts{0};
    // Simulates a transport write failure specifically for the QUERY_STATUS
    // resynchronization probe (write returns -1).
    std::atomic<bool> failQueryStatusWrite{false};

    std::atomic<int> openCount{0};
    std::atomic<int> destroyCount{0};
};

// Byte-stream fake of OpenMVPluginSerialPort_thing. All methods are invoked on
// the production serial worker thread; reply bytes are scheduled with explicit
// due times and delivered strictly in order, modelling an in-flight device
// stream (including a late frame-dump tail before a later reply).
class FakeSerialDevice : public OpenMVPluginSerialPort_thing
{
    Q_OBJECT

public:

    FakeSerialDevice(std::shared_ptr<FakeSerialDevicePlan> plan, const QString &name, QObject *parent = Q_NULLPTR);
    ~FakeSerialDevice() override;

    QString portName() override;
    bool isSerialPort() override { return true; }
    bool isTCPPort() override { return false; }
    void setReadBufferSize(qint64 size) override;
    bool setBaudRate(qint32 baudRate) override;
    bool open(QIODevice::OpenMode mode) override;
    bool flush() override;
    QString errorString() override;
    void clearError() override;
    QByteArray readAll() override;
    qint64 write(const QByteArray &data) override;
    qint64 bytesAvailable() override;
    qint64 bytesToWrite() override;
    bool waitForReadyRead(int msecs) override;
    bool waitForBytesWritten(int msecs) override;
    bool setDataTerminalReady(bool set) override;
    bool setRequestToSend(bool set) override;

    // Stream scheduling (called from the onWrite handler / worker thread).
    // scheduleBytes() never schedules bytes before already-pending bytes.
    void scheduleBytes(const QByteArray &data, qint64 delayMs = 0);
    void scheduleBytesAfterLast(const QByteArray &data, qint64 gapMs);
    qint64 nowMs() const;
    qint64 lastScheduledDueMs() const;

private:

    struct PendingChunk
    {
        qint64 dueMs;
        QByteArray data;
    };

    void collectDue();
    qint64 lastDueMs() const;

    std::shared_ptr<FakeSerialDevicePlan> m_plan;
    QString m_name;
    QElapsedTimer m_clock;
    QList<PendingChunk> m_pending;
    QByteArray m_available;
};

} // namespace Internal
} // namespace OpenMV

#endif // OPENMV_TEST_FAKESERIALDEVICE_H
