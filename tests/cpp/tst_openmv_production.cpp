#include "fakes/fakeiotransport.h"
#include "fakes/fakeserialdevice.h"

#include "openmvconnectopenflow.h"
#include "openmvpluginio.h"
#include "openmvpluginserialport.h"
#include "openmvpluginshutdown.h"

#include <QBuffer>
#include <QColor>
#include <QElapsedTimer>
#include <QEventLoop>
#include <QImage>
#include <QPixmap>
#include <QSignalSpy>
#include <QThread>
#include <QTimer>
#include <QtTest>

#include <atomic>
#include <memory>

using namespace OpenMV::Internal;

namespace {

constexpr int kFrameWidth = 64;
constexpr int kFrameHeight = 64;
// Protocol constant from the official CanMV USBDBG description; kept local so
// these tests are independent of whether the production header declares it.
constexpr int kUsbdbgQueryStatus = 0x8D;

QByteArray makePngSized(int width, int height, QRgb color)
{
    QImage image(width, height, QImage::Format_RGB888);
    image.fill(QColor::fromRgb(color));

    QByteArray encoded;
    QBuffer buffer(&encoded);
    buffer.open(QIODevice::WriteOnly);
    if(!image.save(&buffer, "PNG"))
    {
        return QByteArray();
    }

    return encoded;
}

QByteArray makePng(QRgb color)
{
    return makePngSized(kFrameWidth, kFrameHeight, color);
}

QRgb colorForFrame(int index)
{
    return qRgb(30 + (index * 3), 200 - (index * 5), 10 + (index * 7));
}

int frameIndexForPixel(QRgb pixel)
{
    for(int index = 0; index < 32; ++index)
    {
        const QRgb expected = colorForFrame(index);
        if((qRed(pixel) == qRed(expected)) && (qGreen(pixel) == qGreen(expected)) && (qBlue(pixel) == qBlue(expected)))
        {
            return index;
        }
    }

    return -1;
}

struct FrameFeedState
{
    QList<QByteArray> frames;
    int sizeRequests = 0;
    int currentFrame = -1;
    int offset = 0;
};

// Wires a real OpenMVPluginIO + real OpenMVFrameDecoder to a signal-level fake
// transport that speaks the production FRAME_SIZE / FRAME_DUMP command format.
void installFrameFeed(FakeIoTransport &transport, const std::shared_ptr<FrameFeedState> &state)
{
    transport.setCommandHandler([state](const OpenMVPluginSerialPortCommand &command, FakeIoTransport &fake) {
        const QByteArray &data = command.m_data;

        if((data.size() < 2) || (static_cast<quint8>(data.at(0)) != __USBDBG_CMD))
        {
            fake.respond(OpenMVPluginSerialPortCommandResult(false, QByteArray(), OpenMVPluginSerialPortResultStatus::Disconnected));
            return;
        }

        const int opcode = static_cast<quint8>(data.at(1));

        if(opcode == __USBDBG_FRAME_SIZE)
        {
            const int index = state->sizeRequests;
            state->sizeRequests += 1;

            if(index >= state->frames.size())
            {
                fake.respond(OpenMVPluginSerialPortCommandResult(false, QByteArray(), OpenMVPluginSerialPortResultStatus::Disconnected));
                return;
            }

            state->currentFrame = index;
            state->offset = 0;

            QByteArray header;
            serializeLong(header, kFrameWidth);
            serializeLong(header, kFrameHeight);
            serializeLong(header, state->frames.at(index).size());
            fake.respond(OpenMVPluginSerialPortCommandResult(true, header, OpenMVPluginSerialPortResultStatus::Ok));
        }
        else if(opcode == __USBDBG_FRAME_DUMP)
        {
            if((state->currentFrame < 0) || (state->currentFrame >= state->frames.size()))
            {
                fake.respond(OpenMVPluginSerialPortCommandResult(false, QByteArray(), OpenMVPluginSerialPortResultStatus::Disconnected));
                return;
            }

            const QByteArray &frame = state->frames.at(state->currentFrame);
            const int length = qMin(command.m_responseLen, frame.size() - state->offset);

            if(length <= 0)
            {
                fake.respond(OpenMVPluginSerialPortCommandResult(false, QByteArray(), OpenMVPluginSerialPortResultStatus::Disconnected));
                return;
            }

            const QByteArray chunk = frame.mid(state->offset, length);
            state->offset += length;
            fake.respond(OpenMVPluginSerialPortCommandResult(true, chunk, OpenMVPluginSerialPortResultStatus::Ok));
        }
        else
        {
            fake.respond(OpenMVPluginSerialPortCommandResult(false, QByteArray(), OpenMVPluginSerialPortResultStatus::Disconnected));
        }
    });
}

struct PortCommandResult
{
    OpenMVPluginSerialPortCommandResult result;
    bool gotResult = false;
    qint64 elapsedMs = 0;
};

PortCommandResult runPortCommand(OpenMVPluginSerialPort &port,
                                 const OpenMVPluginSerialPortCommand &command,
                                 int timeoutMs)
{
    PortCommandResult out;
    QEventLoop loop;
    QElapsedTimer timer;
    timer.start();

    const QMetaObject::Connection conn = QObject::connect(&port, &OpenMVPluginSerialPort::commandResult,
                                                          &loop,
                                                          [&](const OpenMVPluginSerialPortCommandResult &result) {
                                                              out.result = result;
                                                              out.gotResult = true;
                                                              loop.quit();
                                                          });

    QTimer::singleShot(timeoutMs, &loop, &QEventLoop::quit);
    port.command(command);
    loop.exec();
    QObject::disconnect(conn);
    out.elapsedMs = timer.elapsed();
    return out;
}

bool openFakePort(OpenMVPluginSerialPort &port, const QString &portName, QString *errorOut, int timeoutMs)
{
    bool gotResult = false;
    QString error;

    QEventLoop loop;
    const QMetaObject::Connection conn = QObject::connect(&port, &OpenMVPluginSerialPort::openResult,
                                                          &loop,
                                                          [&](const QString &message) {
                                                              error = message;
                                                              gotResult = true;
                                                              loop.quit();
                                                          });

    QTimer::singleShot(timeoutMs, &loop, &QEventLoop::quit);
    port.open(portName);
    loop.exec();
    QObject::disconnect(conn);

    if(errorOut)
    {
        *errorOut = error;
    }

    return gotResult && error.isEmpty();
}

QByteArray frameDumpRequest(int length)
{
    QByteArray request;
    serializeByte(request, __USBDBG_CMD);
    serializeByte(request, __USBDBG_FRAME_DUMP);
    serializeLong(request, length);
    return request;
}

QByteArray fwVersionRequest()
{
    QByteArray request;
    serializeByte(request, __USBDBG_CMD);
    serializeByte(request, __USBDBG_FW_VERSION);
    serializeLong(request, FW_VERSION_RESPONSE_LEN);
    return request;
}

struct R3Script
{
    QByteArray version;
    QByteArray partial;
    QByteArray lateTail;
    QByteArray magic;
    int lateTailDelayMs = 400;
    std::atomic<int> frameDumpCount{0};
    std::atomic<int> queryStatusCount{0};
    std::atomic<int> fwVersionCount{0};
    std::atomic<bool> answerQueryStatus{true};
    std::atomic<bool> sendLateTail{true};
};

struct MtuFrameScript
{
    QByteArray frame;
    int width = 128;
    int height = 128;
    int mtu = 64;
    int rejectSize = 0; // if > 0, FRAME_SIZE advertises this compressed size
    std::atomic<int> learnCount{0};
    std::atomic<int> frameSizeCount{0};
    std::atomic<int> frameDumpCount{0};
    int offset = 0;
};

void installMtuFrameScript(FakeIoTransport &transport, const std::shared_ptr<MtuFrameScript> &script)
{
    transport.setCommandHandler([script](const OpenMVPluginSerialPortCommand &command, FakeIoTransport &fake) {
        const QByteArray &data = command.m_data;

        if(data.isEmpty())
        {
            // LEARN_MTU uses an empty write with a 4-byte response length.
            if(command.m_responseLen == 4)
            {
                script->learnCount.fetch_add(1, std::memory_order_acq_rel);
                QByteArray mtu;
                serializeLong(mtu, script->mtu);
                fake.respond(OpenMVPluginSerialPortCommandResult(true, mtu, OpenMVPluginSerialPortResultStatus::Ok));
                return;
            }

            fake.respond(OpenMVPluginSerialPortCommandResult(false, QByteArray(), OpenMVPluginSerialPortResultStatus::Disconnected));
            return;
        }

        if((data.size() < 2) || (static_cast<quint8>(data.at(0)) != __USBDBG_CMD))
        {
            fake.respond(OpenMVPluginSerialPortCommandResult(false, QByteArray(), OpenMVPluginSerialPortResultStatus::Disconnected));
            return;
        }

        const int opcode = static_cast<quint8>(data.at(1));

        if(opcode == __USBDBG_FRAME_SIZE)
        {
            script->frameSizeCount.fetch_add(1, std::memory_order_acq_rel);
            script->offset = 0;

            const int advertisedSize = (script->rejectSize > 0) ? script->rejectSize : script->frame.size();
            QByteArray header;
            serializeLong(header, script->width);
            serializeLong(header, script->height);
            serializeLong(header, advertisedSize);
            fake.respond(OpenMVPluginSerialPortCommandResult(true, header, OpenMVPluginSerialPortResultStatus::Ok));
        }
        else if(opcode == __USBDBG_FRAME_DUMP)
        {
            script->frameDumpCount.fetch_add(1, std::memory_order_acq_rel);

            const int length = qMin(command.m_responseLen, script->frame.size() - script->offset);

            if(length <= 0)
            {
                fake.respond(OpenMVPluginSerialPortCommandResult(false, QByteArray(), OpenMVPluginSerialPortResultStatus::Disconnected));
                return;
            }

            const QByteArray chunk = script->frame.mid(script->offset, length);
            script->offset += length;
            fake.respond(OpenMVPluginSerialPortCommandResult(true, chunk, OpenMVPluginSerialPortResultStatus::Ok));
        }
        else
        {
            fake.respond(OpenMVPluginSerialPortCommandResult(false, QByteArray(), OpenMVPluginSerialPortResultStatus::Disconnected));
        }
    });
}

struct CancelScript
{
    QByteArray partial;
    QByteArray version;
    QByteArray magic;
    std::atomic<bool> answerSync{false};
    std::atomic<bool> answerFw{true};
    std::atomic<int> frameDumpCount{0};
    std::atomic<int> fwVersionCount{0};
    std::atomic<int> queryStatusCount{0};
    std::atomic<int> learnMtuCount{0};
};

std::shared_ptr<FakeSerialDevicePlan> makeCancelPlan(const std::shared_ptr<CancelScript> &script)
{
    std::shared_ptr<FakeSerialDevicePlan> plan = std::make_shared<FakeSerialDevicePlan>();
    plan->onWrite = [script](const QByteArray &rawWrite, FakeSerialDevice &device) {
        if((rawWrite.size() < 2) || (static_cast<quint8>(rawWrite.at(0)) != __USBDBG_CMD))
        {
            return;
        }

        const int opcode = static_cast<quint8>(rawWrite.at(1));

        if(opcode == __USBDBG_FRAME_DUMP)
        {
            script->frameDumpCount.fetch_add(1, std::memory_order_acq_rel);
            device.scheduleBytes(script->partial, 0);
        }
        else if(opcode == kUsbdbgQueryStatus)
        {
            script->queryStatusCount.fetch_add(1, std::memory_order_acq_rel);

            if(script->answerSync.load(std::memory_order_acquire))
            {
                device.scheduleBytes(script->magic, 0);
            }
        }
        else if(opcode == __USBDBG_FW_VERSION)
        {
            script->fwVersionCount.fetch_add(1, std::memory_order_acq_rel);

            if(script->answerFw.load(std::memory_order_acquire))
            {
                device.scheduleBytes(script->version, 0);
            }
        }
        else if(opcode == __USBDBG_LEARN_MTU)
        {
            script->learnMtuCount.fetch_add(1, std::memory_order_acq_rel);
            // Deliberately no reply: exercises learn-MTU failure/cancel paths.
        }
    };
    return plan;
}

std::shared_ptr<FakeSerialDevicePlan> makeR3Plan(const std::shared_ptr<R3Script> &script)
{
    std::shared_ptr<FakeSerialDevicePlan> plan = std::make_shared<FakeSerialDevicePlan>();
    plan->onWrite = [script](const QByteArray &rawWrite, FakeSerialDevice &device) {
        if((rawWrite.size() < 2) || (static_cast<quint8>(rawWrite.at(0)) != __USBDBG_CMD))
        {
            return;
        }

        const int opcode = static_cast<quint8>(rawWrite.at(1));

        if(opcode == __USBDBG_FRAME_DUMP)
        {
            script->frameDumpCount.fetch_add(1, std::memory_order_acq_rel);
            device.scheduleBytes(script->partial, 0);

            if(script->sendLateTail.load(std::memory_order_acquire))
            {
                device.scheduleBytes(script->lateTail, script->lateTailDelayMs);
            }
        }
        else if(opcode == kUsbdbgQueryStatus)
        {
            script->queryStatusCount.fetch_add(1, std::memory_order_acq_rel);

            if(script->answerQueryStatus.load(std::memory_order_acquire))
            {
                device.scheduleBytesAfterLast(script->magic, 10);
            }
        }
        else if(opcode == __USBDBG_FW_VERSION)
        {
            script->fwVersionCount.fetch_add(1, std::memory_order_acq_rel);
            device.scheduleBytes(script->version, 0);
        }
    };
    return plan;
}

} // namespace

class TestOpenMVProduction : public QObject
{
    Q_OBJECT

private slots:

    void cleanup()
    {
        OpenMVFrameDecoder::setTestDecodeDelayMs(0);
    }

    // R1: with input faster than decode, the mailbox is always full. A valid
    // completed frame must still be displayed while input is still arriving,
    // and the mailbox must never hold more than one pending frame.
    void continuousInputStillDisplaysCompletedFrame()
    {
        constexpr int totalFrames = 20;

        std::shared_ptr<FrameFeedState> state = std::make_shared<FrameFeedState>();
        for(int i = 0; i < totalFrames; ++i)
        {
            const QByteArray png = makePng(colorForFrame(i));
            QVERIFY2(!png.isEmpty() && (png.size() > 3), "failed to generate test PNG");
            state->frames.append(png);
        }

        FakeIoTransport transport;
        installFrameFeed(transport, state);

        OpenMVFrameDecoder::setTestDecodeDelayMs(80);
        OpenMVPluginIO io(&transport);

        QList<int> displayedFrames;
        int framesStartedAtFirstDisplay = -1;
        bool sawPending = false;
        bool sawInFlight = false;
        bool pendingOverflow = false;
        int maxPending = 0;
        int maxInFlight = 0;

        connect(&io, &OpenMVPluginIO::frameBufferData, this, [&](const QPixmap &pixmap) {
            const int frameIndex = frameIndexForPixel(pixmap.toImage().pixel(0, 0));
            displayedFrames.append(frameIndex);
            if(framesStartedAtFirstDisplay < 0)
            {
                framesStartedAtFirstDisplay = state->sizeRequests;
            }
        });

        QTimer feedTimer;
        feedTimer.setInterval(5);
        connect(&feedTimer, &QTimer::timeout, this, [&] {
            if(state->sizeRequests >= totalFrames)
            {
                feedTimer.stop();
                return;
            }

            if(!io.frameSizeDumpQueued())
            {
                io.frameSizeDump();
            }
        });

        QTimer sampleTimer;
        sampleTimer.setInterval(2);
        connect(&sampleTimer, &QTimer::timeout, this, [&] {
            const int pending = io.pendingDecodeFrameCount();
            const int inFlight = io.isDecodeInFlight() ? 1 : 0;
            maxPending = qMax(maxPending, pending);
            maxInFlight = qMax(maxInFlight, inFlight);
            sawPending = sawPending || (pending > 0);
            sawInFlight = sawInFlight || (inFlight > 0);
            pendingOverflow = pendingOverflow || (pending > 1) || (inFlight > 1);
        });

        feedTimer.start();
        sampleTimer.start();
        io.frameSizeDump(); // start the first request immediately

        QTRY_VERIFY_WITH_TIMEOUT((state->sizeRequests >= totalFrames)
                                 && (!io.frameSizeDumpQueued())
                                 && (!io.isDecodeInFlight())
                                 && (io.pendingDecodeFrameCount() == 0)
                                 && (!displayedFrames.isEmpty())
                                 && (displayedFrames.last() == (totalFrames - 1)), 10000);

        feedTimer.stop();
        sampleTimer.stop();
        QTest::qWait(100);
        sampleTimer.start();
        QTest::qWait(20);
        sampleTimer.stop();

        QVERIFY2(framesStartedAtFirstDisplay > 0, "no frame was displayed");
        QVERIFY2(framesStartedAtFirstDisplay < totalFrames,
                 qPrintable(QStringLiteral("first display only happened after input stopped: framesStartedAtFirstDisplay=%1 total=%2")
                            .arg(framesStartedAtFirstDisplay).arg(totalFrames)));
        QVERIFY2(sawPending, "test did not exercise the pending-frame mailbox path");
        QVERIFY2(sawInFlight, "test did not observe an in-flight decode");
        QVERIFY2(!pendingOverflow, "pending/in-flight frame count exceeded the mailbox bound");
        QVERIFY2(maxPending <= 1, "more than one pending frame was observed");
        QVERIFY2(maxInFlight <= 1, "more than one in-flight decode was observed");
        QVERIFY2(displayedFrames.size() < totalFrames,
                 qPrintable(QStringLiteral("expected drops under pressure; displayed=%1").arg(displayedFrames.size())));
        QCOMPARE(displayedFrames.last(), totalFrames - 1);
        QVERIFY2(displayedFrames.first() >= 0, "first displayed frame could not be identified");
    }

    // A result from an invalidated frame epoch must never be displayed, even
    // while a newer pending frame is queued.
    void staleEpochResultIsDropped()
    {
        std::shared_ptr<FrameFeedState> state = std::make_shared<FrameFeedState>();
        const QByteArray first = makePng(colorForFrame(0));
        const QByteArray second = makePng(colorForFrame(1));
        QVERIFY(!first.isEmpty() && !second.isEmpty());
        state->frames.append(first);
        state->frames.append(second);

        FakeIoTransport transport;
        installFrameFeed(transport, state);

        OpenMVFrameDecoder::setTestDecodeDelayMs(80);
        OpenMVPluginIO io(&transport);

        QList<int> displayedFrames;
        connect(&io, &OpenMVPluginIO::frameBufferData, this, [&](const QPixmap &pixmap) {
            displayedFrames.append(frameIndexForPixel(pixmap.toImage().pixel(0, 0)));
        });

        io.frameSizeDump();
        QTRY_VERIFY_WITH_TIMEOUT((state->sizeRequests == 1) && io.isDecodeInFlight(), 3000);

        // Invalidate the first frame while its decode is still in flight, then
        // request a new frame. The old result arrives first and must be dropped.
        io.invalidateFrames();
        io.frameSizeDump();

        QTRY_VERIFY_WITH_TIMEOUT((state->sizeRequests >= 2)
                                 && (!io.frameSizeDumpQueued())
                                 && (!io.isDecodeInFlight())
                                 && (io.pendingDecodeFrameCount() == 0)
                                 && (!displayedFrames.isEmpty()), 5000);
        QTest::qWait(150);

        QCOMPARE(displayedFrames, QList<int>({1}));
    }

    // R2: the gate must never report completion while a worker thread is still
    // executing; it emits a wait notice after the soft delay and keeps waiting.
    void shutdownGateWaitsForUncooperativeWorker()
    {
        std::atomic_bool release{false};
        QThread *worker = QThread::create([&release] {
            while(!release.load(std::memory_order_acquire))
            {
                QThread::msleep(5);
            }
        });
        QVERIFY(worker);
        worker->start();
        QVERIFY(worker->isRunning());

        OpenMVShutdownGate gate;
        QSignalSpy stoppedSpy(&gate, &OpenMVShutdownGate::allStopped);
        QSignalSpy noticeSpy(&gate, &OpenMVShutdownGate::waitNotice);
        gate.setPollIntervalMs(10);
        gate.setNoticeDelayMs(50);
        gate.setWorkers(QList<OpenMVShutdownGate::Worker>{
            OpenMVShutdownGate::Worker{QStringLiteral("stuck-worker"),
                                       [] {},
                                       [worker] { return worker->isRunning(); }},
        });
        gate.start();

        // Completion is always asynchronous and never emitted inside start().
        QCOMPARE(stoppedSpy.count(), 0);

        QTRY_COMPARE_WITH_TIMEOUT(noticeSpy.count(), 1, 3000);
        QTest::qWait(100);
        QCOMPARE(stoppedSpy.count(), 0);
        QVERIFY(worker->isRunning());
        QVERIFY(!gate.isFinished());
        QVERIFY(!gate.allWorkersStopped());

        release.store(true, std::memory_order_release);
        QTRY_COMPARE_WITH_TIMEOUT(stoppedSpy.count(), 1, 3000);
        QVERIFY(gate.isFinished());
        QVERIFY(!worker->isRunning());
        QVERIFY(worker->wait(1000));
        delete worker;

        QTest::qWait(50);
        QCOMPARE(stoppedSpy.count(), 1);
    }

    void shutdownGateCompletesAsynchronouslyWhenIdle()
    {
        OpenMVShutdownGate gate;
        QSignalSpy stoppedSpy(&gate, &OpenMVShutdownGate::allStopped);
        QSignalSpy noticeSpy(&gate, &OpenMVShutdownGate::waitNotice);
        gate.setPollIntervalMs(10);
        gate.setNoticeDelayMs(0);
        gate.setWorkers(QList<OpenMVShutdownGate::Worker>{
            OpenMVShutdownGate::Worker{QStringLiteral("idle-worker"), [] {}, [] { return false; }},
        });
        gate.start();

        QCOMPARE(stoppedSpy.count(), 0);
        QTRY_COMPARE_WITH_TIMEOUT(stoppedSpy.count(), 1, 2000);
        QCOMPARE(noticeSpy.count(), 0);
        QVERIFY(gate.isFinished());
        QVERIFY(gate.allWorkersStopped());
    }

    // R2: production serial worker over budget. shutdownThread() returns false
    // while the worker is still in a blocking open; the plugin-level gate must
    // keep waiting until the real thread exits before allowing shutdown to
    // complete. The fake device is the code-in-module worker sentinel.
    void overBudgetSerialWorkerDefersShutdownUntilThreadStops()
    {
        std::shared_ptr<FakeSerialDevicePlan> plan = std::make_shared<FakeSerialDevicePlan>();
        plan->openDelayMs = 400;

        OpenMVPluginSerialPort port(-1, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        port.open(QStringLiteral("fake"));
        QTRY_VERIFY_WITH_TIMEOUT(plan->openCount.load(std::memory_order_acquire) > 0, 2000);

        QVERIFY2(!port.shutdownThread(50), "worker unexpectedly stopped while blocked in open()");
        QVERIFY(port.isWorkerRunning());
        QCOMPARE(plan->destroyCount.load(std::memory_order_acquire), 0);

        OpenMVShutdownGate gate;
        QSignalSpy stoppedSpy(&gate, &OpenMVShutdownGate::allStopped);
        QSignalSpy noticeSpy(&gate, &OpenMVShutdownGate::waitNotice);
        gate.setPollIntervalMs(10);
        gate.setNoticeDelayMs(50);
        gate.setWorkers(QList<OpenMVShutdownGate::Worker>{
            OpenMVShutdownGate::Worker{QStringLiteral("serial transport"),
                                       [&port] { port.requestShutdown(); },
                                       [&port] { return port.isWorkerRunning(); }},
        });
        gate.start();

        QTRY_COMPARE_WITH_TIMEOUT(noticeSpy.count(), 1, 2000);
        QCOMPARE(stoppedSpy.count(), 0);
        QVERIFY(port.isWorkerRunning());
        QVERIFY(!gate.isFinished());

        QTRY_COMPARE_WITH_TIMEOUT(stoppedSpy.count(), 1, 4000);
        QVERIFY(!port.isWorkerRunning());
        QVERIFY(plan->destroyCount.load(std::memory_order_acquire) >= 1);
        QVERIFY(port.shutdownThread(1000));
    }

    // R2: production decoder worker over budget. A slow decode keeps the worker
    // thread inside plugin code past the wait budget; the gate must defer
    // completion until the decode returns and the thread exits.
    void overBudgetDecoderDefersShutdownUntilThreadStops()
    {
        std::shared_ptr<FrameFeedState> state = std::make_shared<FrameFeedState>();
        const QByteArray png = makePng(colorForFrame(0));
        QVERIFY(!png.isEmpty());
        state->frames.append(png);

        FakeIoTransport transport;
        installFrameFeed(transport, state);

        OpenMVFrameDecoder::setTestDecodeDelayMs(400);
        OpenMVPluginIO io(&transport);

        io.frameSizeDump();
        QTRY_VERIFY_WITH_TIMEOUT(io.isDecodeInFlight() && io.isDecoderRunning(), 3000);

        // isDecodeInFlight() becomes true when the request is dispatched; give
        // the decoder thread time to actually enter the slow decode before
        // asserting that the shutdown wait budget cannot reap it early.
        QTest::qWait(100);
        QVERIFY(io.isDecoderRunning());

        QVERIFY2(!io.shutdownDecoder(50), "decoder unexpectedly stopped while a slow decode was running");
        QVERIFY(io.isDecoderRunning());

        OpenMVShutdownGate gate;
        QSignalSpy stoppedSpy(&gate, &OpenMVShutdownGate::allStopped);
        QSignalSpy noticeSpy(&gate, &OpenMVShutdownGate::waitNotice);
        gate.setPollIntervalMs(10);
        gate.setNoticeDelayMs(50);
        gate.setWorkers(QList<OpenMVShutdownGate::Worker>{
            OpenMVShutdownGate::Worker{QStringLiteral("frame decoder"),
                                       [&io] { io.requestDecoderShutdown(); },
                                       [&io] { return io.isDecoderRunning(); }},
        });
        gate.start();

        QTRY_COMPARE_WITH_TIMEOUT(noticeSpy.count(), 1, 2000);
        QCOMPARE(stoppedSpy.count(), 0);
        QVERIFY(io.isDecoderRunning());
        QVERIFY(!gate.isFinished());

        QTRY_COMPARE_WITH_TIMEOUT(stoppedSpy.count(), 1, 4000);
        QVERIFY(!io.isDecoderRunning());
        QVERIFY(io.shutdownDecoder(1000));
    }

    // R3: a late frame-dump tail that arrives after the old quiet-window drain
    // would have finished, immediately before the next reply, must not be
    // consumed as that reply. The host sends USBDBG_QUERY_STATUS (0x8D), scans
    // for the 0xFFEEBBAA sentinel, discards the tail, and only then reads the
    // next command's response. No new open is involved.
    void lateFrameTailAfterDrainWindowIsResynchronized()
    {
        std::shared_ptr<R3Script> script = std::make_shared<R3Script>();
        script->version = QByteArray::fromHex("0102030405060708090a0b0c");
        script->partial = QByteArray("PPPP");
        script->lateTail = QByteArray("TTTTTTTT");
        script->magic = QByteArray::fromHex("aabbeeff");
        script->lateTailDelayMs = 400; // > old quiet window and old 300ms max drain

        std::shared_ptr<FakeSerialDevicePlan> plan = makeR3Plan(script);
        OpenMVPluginSerialPort port(-1, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        QString openError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &openError, 5000), qPrintable(openError));
        QCOMPARE(script->queryStatusCount.load(std::memory_order_acquire), 0);

        const PortCommandResult frame = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(frameDumpRequest(16), 16, 0, 0, true, true),
            6000);

        QVERIFY(frame.gotResult);
        QVERIFY2(!frame.result.m_ok, "incomplete frame dump must not be reported as success");
        QCOMPARE(frame.result.m_status, OpenMVPluginSerialPortResultStatus::TimedOut);
        QVERIFY2(frame.elapsedMs >= 350,
                 qPrintable(QStringLiteral("resync returned before the late tail/marker window: %1ms").arg(frame.elapsedMs)));
        QVERIFY(script->queryStatusCount.load(std::memory_order_acquire) >= 1);

        // The next reply is sent only after the late tail; the resync sentinel
        // must have discarded the tail, so this read is byte-aligned.
        const PortCommandResult version = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);

        QVERIFY(version.gotResult);
        QVERIFY(version.result.m_ok);
        QCOMPARE(version.result.m_status, OpenMVPluginSerialPortResultStatus::Ok);
        QCOMPARE(version.result.m_data, script->version);
        QVERIFY(version.elapsedMs < 1000);
        QCOMPARE(plan->openCount.load(std::memory_order_acquire), 1);
        QCOMPARE(plan->destroyCount.load(std::memory_order_acquire), 0);
        QVERIFY(port.shutdownThread(1000));
    }

    // R3 negative path: if the status-marker probe is not answered, the port is
    // closed and the session is treated as requiring recovery. A plain reopen
    // is not accepted as synchronization: the next open requires the marker
    // before it can succeed. Only then is a normal command accepted.
    void resyncFailureClosesPortAndReopenRequiresStatusMarker()
    {
        std::shared_ptr<R3Script> script = std::make_shared<R3Script>();
        script->version = QByteArray::fromHex("1102030405060708090a0b0c");
        script->partial = QByteArray("PPPP");
        script->lateTail = QByteArray("TTTTTTTT");
        script->magic = QByteArray::fromHex("aabbeeff");
        script->lateTailDelayMs = 300;
        script->answerQueryStatus.store(false, std::memory_order_release);

        std::shared_ptr<FakeSerialDevicePlan> plan = makeR3Plan(script);
        OpenMVPluginSerialPort port(-1, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        QString openError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &openError, 5000), qPrintable(openError));

        const PortCommandResult frame = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(frameDumpRequest(16), 16, 0, 0, true, true),
            8000);

        QVERIFY(frame.gotResult);
        QVERIFY(!frame.result.m_ok);
        QCOMPARE(frame.result.m_status, OpenMVPluginSerialPortResultStatus::Disconnected);
        QVERIFY2(frame.elapsedMs >= 800,
                 qPrintable(QStringLiteral("resync failure returned too early: %1ms").arg(frame.elapsedMs)));
        QVERIFY(script->queryStatusCount.load(std::memory_order_acquire) >= 1);

        // The port was closed on resync failure; a following command must not be
        // written to the unaligned stream.
        const PortCommandResult whileClosed = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            2000);
        QVERIFY(whileClosed.gotResult);
        QVERIFY(!whileClosed.result.m_ok);
        QCOMPARE(whileClosed.result.m_status, OpenMVPluginSerialPortResultStatus::Disconnected);
        QCOMPARE(script->fwVersionCount.load(std::memory_order_acquire), 0);

        // Reopen without a status marker: rejected, because close/open is not
        // assumed to reset the device parser or flush a residual tail.
        QString reopenError;
        QVERIFY2(!openFakePort(port, QStringLiteral("fake"), &reopenError, 6000),
                 "reopen without a status marker was accepted");
        QVERIFY(!reopenError.isEmpty());
        QCOMPARE(script->fwVersionCount.load(std::memory_order_acquire), 0);

        // Reopen with the protocol marker: accepted and byte-aligned.
        script->answerQueryStatus.store(true, std::memory_order_release);
        const int queriesBefore = script->queryStatusCount.load(std::memory_order_acquire);
        QString reopenError2;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &reopenError2, 6000), qPrintable(reopenError2));
        QVERIFY(script->queryStatusCount.load(std::memory_order_acquire) > queriesBefore);

        const PortCommandResult version = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);
        QVERIFY(version.gotResult);
        QVERIFY(version.result.m_ok);
        QCOMPARE(version.result.m_status, OpenMVPluginSerialPortResultStatus::Ok);
        QCOMPARE(version.result.m_data, script->version);
        QVERIFY(port.shutdownThread(1000));
    }

    // R4: production IO parser + decoder with a learned MTU smaller than the
    // compressed frame; the frame is split into multiple FRAME_DUMP commands,
    // reassembled, decoded and displayed.
    void learnedMtuMultiChunkFrameRoundTrip()
    {
        std::shared_ptr<MtuFrameScript> script = std::make_shared<MtuFrameScript>();
        script->width = 128;
        script->height = 128;
        script->mtu = 64;
        script->frame = makePngSized(script->width, script->height, colorForFrame(5));
        QVERIFY2(script->frame.size() > script->mtu, "test frame must require multiple chunks at MTU 64");

        FakeIoTransport transport;
        installMtuFrameScript(transport, script);
        OpenMVPluginIO io(&transport);

        QSignalSpy learnedSpy(&io, &OpenMVPluginIO::learnedMTU);
        QList<int> displayedFrames;
        connect(&io, &OpenMVPluginIO::frameBufferData, this, [&](const QPixmap &pixmap) {
            displayedFrames.append(frameIndexForPixel(pixmap.toImage().pixel(0, 0)));
        });

        io.learnMTU();
        QTRY_COMPARE_WITH_TIMEOUT(learnedSpy.count(), 1, 3000);
        QCOMPARE(learnedSpy.at(0).at(0).toBool(), true);

        io.frameSizeDump();
        QTRY_VERIFY_WITH_TIMEOUT((!displayedFrames.isEmpty())
                                 && (!io.frameSizeDumpQueued())
                                 && (!io.isDecodeInFlight())
                                 && (io.pendingDecodeFrameCount() == 0)
                                 && (script->frameSizeCount.load(std::memory_order_acquire) == 1), 5000);

        const int expectedChunks = (script->frame.size() + script->mtu - 1) / script->mtu;
        QVERIFY(expectedChunks >= 2);
        QCOMPARE(script->frameDumpCount.load(std::memory_order_acquire), expectedChunks);
        QCOMPARE(displayedFrames.last(), 5);
    }

    // R4: an oversized frame (too many chunks at the learned MTU) is rejected
    // before any FRAME_DUMP command is sent; production parser emits an empty
    // frame and keeps the command queue clean.
    void oversizedFrameChunkCountIsRejectedBeforeAnyDump()
    {
        std::shared_ptr<MtuFrameScript> script = std::make_shared<MtuFrameScript>();
        script->frame = makePng(colorForFrame(0));
        script->mtu = 64;
        script->rejectSize = 2000000; // 2,000,000 / 64 = 31250 chunks > 16384

        FakeIoTransport transport;
        installMtuFrameScript(transport, script);
        OpenMVPluginIO io(&transport);

        QSignalSpy learnedSpy(&io, &OpenMVPluginIO::learnedMTU);
        QSignalSpy emptySpy(&io, &OpenMVPluginIO::frameBufferEmpty);

        io.learnMTU();
        QTRY_COMPARE_WITH_TIMEOUT(learnedSpy.count(), 1, 3000);
        QCOMPARE(learnedSpy.at(0).at(0).toBool(), true);

        io.frameSizeDump();
        QTRY_VERIFY_WITH_TIMEOUT((emptySpy.count() >= 1) && (!io.frameSizeDumpQueued()), 3000);

        QCOMPARE(script->frameSizeCount.load(std::memory_order_acquire), 1);
        QCOMPARE(script->frameDumpCount.load(std::memory_order_acquire), 0);
        QCOMPARE(emptySpy.last().at(0).toBool(), true);
    }

    // R4: cancelling a production transport command mid-read closes the port and
    // marks the session as requiring the protocol marker; a later reopen must
    // send QUERY_STATUS before the stream is used again.
    void cancelledCommandClosesPortAndNextOpenRequiresMarker()
    {
        std::shared_ptr<CancelScript> script = std::make_shared<CancelScript>();
        script->partial = QByteArray("PPPP");
        script->version = QByteArray::fromHex("2102030405060708090a0b0c");
        script->magic = QByteArray::fromHex("aabbeeff");

        std::shared_ptr<FakeSerialDevicePlan> plan = makeCancelPlan(script);
        OpenMVPluginSerialPort port(-1, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        QString openError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &openError, 5000), qPrintable(openError));

        OpenMVPluginSerialPortCommandResult cancelledResult;
        bool gotCancelled = false;
        qint64 cancelElapsedMs = 0;
        QEventLoop loop;
        QElapsedTimer timer;
        timer.start();
        const QMetaObject::Connection conn = connect(&port, &OpenMVPluginSerialPort::commandResult,
                                                     &loop, [&](const OpenMVPluginSerialPortCommandResult &result) {
                                                         cancelledResult = result;
                                                         gotCancelled = true;
                                                         cancelElapsedMs = timer.elapsed();
                                                         loop.quit();
                                                     });
        QTimer::singleShot(40, &loop, [&port] { port.cancelCurrentCommand(); });
        QTimer::singleShot(3000, &loop, &QEventLoop::quit);
        port.command(OpenMVPluginSerialPortCommand(frameDumpRequest(16), 16, 0, 0, true, true));
        loop.exec();
        disconnect(conn);

        QVERIFY(gotCancelled);
        QVERIFY(!cancelledResult.m_ok);
        QCOMPARE(cancelledResult.m_status, OpenMVPluginSerialPortResultStatus::Cancelled);
        QVERIFY2(cancelElapsedMs < 1000,
                 qPrintable(QStringLiteral("cancel took too long: %1ms").arg(cancelElapsedMs)));
        QCOMPARE(script->frameDumpCount.load(std::memory_order_acquire), 1);

        const PortCommandResult whileClosed = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            2000);
        QVERIFY(whileClosed.gotResult);
        QVERIFY(!whileClosed.result.m_ok);
        QCOMPARE(whileClosed.result.m_status, OpenMVPluginSerialPortResultStatus::Disconnected);
        QCOMPARE(script->fwVersionCount.load(std::memory_order_acquire), 0);

        // The next open must perform the protocol status-marker probe.
        script->answerSync.store(true, std::memory_order_release);
        QString reopenError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &reopenError, 5000), qPrintable(reopenError));
        QVERIFY(script->queryStatusCount.load(std::memory_order_acquire) >= 1);

        const PortCommandResult version = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);
        QVERIFY(version.gotResult);
        QVERIFY(version.result.m_ok);
        QCOMPARE(version.result.m_status, OpenMVPluginSerialPortResultStatus::Ok);
        QCOMPARE(version.result.m_data, script->version);
        QVERIFY(port.shutdownThread(1000));
    }

    // R3 follow-up: even an EMPTY response timeout closed the port after the
    // command was written; a late reply is still possible, so the next open
    // must pass the status-marker probe instead of assuming close/open is sync.
    void emptyResponseTimeoutRequiresStatusMarkerOnReopen()
    {
        std::shared_ptr<CancelScript> script = std::make_shared<CancelScript>();
        script->version = QByteArray::fromHex("3102030405060708090a0b0c");
        script->magic = QByteArray::fromHex("aabbeeff");
        script->answerSync.store(false, std::memory_order_release);
        script->answerFw.store(false, std::memory_order_release);

        std::shared_ptr<FakeSerialDevicePlan> plan = makeCancelPlan(script);
        OpenMVPluginSerialPort port(150, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        QString openError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &openError, 5000), qPrintable(openError));

        const PortCommandResult timedOut = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);

        QVERIFY(timedOut.gotResult);
        QVERIFY(!timedOut.result.m_ok);
        QCOMPARE(timedOut.result.m_status, OpenMVPluginSerialPortResultStatus::TimedOut);
        QVERIFY(timedOut.result.m_data.isEmpty());
        QVERIFY(timedOut.elapsedMs >= 100);
        QCOMPARE(script->fwVersionCount.load(std::memory_order_acquire), 1);

        // Plain reopen without a marker must be rejected after an empty timeout.
        QString reopenError;
        QVERIFY2(!openFakePort(port, QStringLiteral("fake"), &reopenError, 6000),
                 "reopen after an empty-response timeout was accepted without a status marker");
        QVERIFY(!reopenError.isEmpty());

        // Marker probe succeeds, then the next read is aligned.
        script->answerSync.store(true, std::memory_order_release);
        script->answerFw.store(true, std::memory_order_release);
        const int queriesBefore = script->queryStatusCount.load(std::memory_order_acquire);
        QString reopenError2;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &reopenError2, 6000), qPrintable(reopenError2));
        QVERIFY(script->queryStatusCount.load(std::memory_order_acquire) > queriesBefore);

        const PortCommandResult version = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);
        QVERIFY(version.gotResult);
        QVERIFY(version.result.m_ok);
        QCOMPARE(version.result.m_data, script->version);
        QVERIFY(port.shutdownThread(1000));
    }

    // R3 follow-up: learn-MTU writes raw probe packets without a normal reply
    // framing. Cancelling/failing after those writes closes the port, so the
    // next open must also require the protocol status marker.
    void learnMtuCancelRequiresStatusMarkerOnReopen()
    {
        std::shared_ptr<CancelScript> script = std::make_shared<CancelScript>();
        script->version = QByteArray::fromHex("4102030405060708090a0b0c");
        script->magic = QByteArray::fromHex("aabbeeff");
        script->answerSync.store(false, std::memory_order_release);

        std::shared_ptr<FakeSerialDevicePlan> plan = makeCancelPlan(script);
        OpenMVPluginSerialPort port(-1, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        QString openError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &openError, 5000), qPrintable(openError));

        OpenMVPluginSerialPortCommandResult cancelledResult;
        bool gotCancelled = false;
        const QMetaObject::Connection conn = connect(&port, &OpenMVPluginSerialPort::commandResult,
                                                     this, [&](const OpenMVPluginSerialPortCommandResult &result) {
                                                         cancelledResult = result;
                                                         gotCancelled = true;
                                                     });

        // Empty data + responseLen 4 is the production learn-MTU command form.
        port.command(OpenMVPluginSerialPortCommand(QByteArray(), 4, 0, 0));
        QTRY_VERIFY_WITH_TIMEOUT(script->learnMtuCount.load(std::memory_order_acquire) > 0, 3000);
        port.cancelCurrentCommand();
        QTRY_VERIFY_WITH_TIMEOUT(gotCancelled, 3000);
        disconnect(conn);

        QVERIFY(!cancelledResult.m_ok);
        QCOMPARE(cancelledResult.m_status, OpenMVPluginSerialPortResultStatus::Cancelled);

        // Plain reopen without marker is rejected.
        QString reopenError;
        QVERIFY2(!openFakePort(port, QStringLiteral("fake"), &reopenError, 6000),
                 "reopen after learn-MTU cancellation was accepted without a status marker");
        QVERIFY(!reopenError.isEmpty());

        // Marker-confirmed reopen is accepted and subsequent framing is aligned.
        script->answerSync.store(true, std::memory_order_release);
        const int queriesBefore = script->queryStatusCount.load(std::memory_order_acquire);
        QString reopenError2;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &reopenError2, 6000), qPrintable(reopenError2));
        QVERIFY(script->queryStatusCount.load(std::memory_order_acquire) > queriesBefore);

        const PortCommandResult version = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);
        QVERIFY(version.gotResult);
        QVERIFY(version.result.m_ok);
        QCOMPARE(version.result.m_data, script->version);
        QVERIFY(port.shutdownThread(1000));
    }

    // N1: firmware that never answers QUERY_STATUS (0x8D) must not be silently
    // treated as synchronized on a plain reopen. The error must explain that
    // reconnect/power-cycle alone is not proof; only an explicit, operator-
    // confirmed legacy recovery may open an unverified session, and the state
    // is re-required after the next written-then-closed failure. Arming never
    // bypasses a marker probe when the marker is actually answered.
    void unsupportedMarkerRequiresExplicitLegacyRecovery()
    {
        std::shared_ptr<CancelScript> script = std::make_shared<CancelScript>();
        script->version = QByteArray::fromHex("5102030405060708090a0b0c");
        script->magic = QByteArray::fromHex("aabbeeff");
        script->answerSync.store(false, std::memory_order_release);
        script->answerFw.store(false, std::memory_order_release);

        std::shared_ptr<FakeSerialDevicePlan> plan = makeCancelPlan(script);
        OpenMVPluginSerialPort port(150, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        // No recovery can be armed when no resynchronization is required.
        QVERIFY(!port.syncRecoveryRequired());
        QVERIFY(!port.armLegacyRecoveryForUnverifiedSession(true));

        QString openError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &openError, 5000), qPrintable(openError));

        // Empty response timeout: command was written, port closes, sync is required.
        const PortCommandResult timedOut = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);
        QVERIFY(timedOut.gotResult);
        QVERIFY(!timedOut.result.m_ok);
        QCOMPARE(timedOut.result.m_status, OpenMVPluginSerialPortResultStatus::TimedOut);
        QVERIFY(port.syncRecoveryRequired());

        // Plain reopen with no marker and no explicit recovery is rejected with
        // an honest prompt: reconnect/power-cycle alone is not proof.
        QString reopenError;
        QVERIFY2(!openFakePort(port, QStringLiteral("fake"), &reopenError, 6000),
                 "reopen on marker-less firmware was accepted without explicit recovery");
        QVERIFY(!reopenError.isEmpty());
        QVERIFY2(reopenError.contains(QStringLiteral("QUERY_STATUS")), qPrintable(reopenError));
        QVERIFY2(reopenError.contains(QStringLiteral("cannot prove")), qPrintable(reopenError));
        QVERIFY2(!reopenError.contains(QStringLiteral("Reconnect or power-cycle the device.")), qPrintable(reopenError));
        QVERIFY(port.syncRecoveryRequired());

        // Explicit confirmation is mandatory; false must not arm anything.
        QVERIFY(!port.armLegacyRecoveryForUnverifiedSession(false));
        QVERIFY(port.syncRecoveryRequired());
        QVERIFY(!port.lastOpenUsedLegacyRecovery());

        // Explicit operator-confirmed recovery: open still probes QUERY_STATUS
        // first, then falls back to the unverified legacy session.
        QVERIFY(port.armLegacyRecoveryForUnverifiedSession(true));
        QString legacyOpenError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &legacyOpenError, 6000), qPrintable(legacyOpenError));
        QVERIFY(port.lastOpenUsedLegacyRecovery());
        QVERIFY(!port.syncRecoveryRequired());
        QCOMPARE(script->queryStatusCount.load(std::memory_order_acquire) >= 2, true);

        // A subsequent written-then-closed failure requires sync again; the
        // previous arming is consumed and a plain reopen is rejected again.
        const PortCommandResult secondTimeout = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);
        QVERIFY(secondTimeout.gotResult);
        QVERIFY(!secondTimeout.result.m_ok);
        QVERIFY(port.syncRecoveryRequired());

        QString secondReopenError;
        QVERIFY2(!openFakePort(port, QStringLiteral("fake"), &secondReopenError, 6000),
                 "plain reopen after a second desync was accepted; arming was not single-use");
        QVERIFY(port.syncRecoveryRequired());

        // If the marker IS answered, arming must not skip it: open succeeds via
        // the verified marker path and is not reported as legacy recovery.
        script->answerSync.store(true, std::memory_order_release);
        script->answerFw.store(true, std::memory_order_release);
        const int queriesBefore = script->queryStatusCount.load(std::memory_order_acquire);
        QVERIFY(port.armLegacyRecoveryForUnverifiedSession(true));
        QString markerOpenError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &markerOpenError, 6000), qPrintable(markerOpenError));
        QVERIFY(!port.lastOpenUsedLegacyRecovery());
        QVERIFY(!port.syncRecoveryRequired());
        QVERIFY(script->queryStatusCount.load(std::memory_order_acquire) > queriesBefore);

        const PortCommandResult version = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);
        QVERIFY(version.gotResult);
        QVERIFY(version.result.m_ok);
        QCOMPARE(version.result.m_data, script->version);
        QVERIFY(port.shutdownThread(1000));
    }

    // N1 follow-up (issue 1): the connect control flow must bind openResult for
    // each attempt independently. Here phase 0 requires legacy recovery, the
    // user confirms, and phase 1 explicitly fails to open. The original
    // phase-1 error must be returned as Failed so connectClicked never treats
    // the phase-1 attempt as a successful open or continues into the handshake.
    void connectOpenFlowSecondPhaseFailurePreservesError()
    {
        std::shared_ptr<CancelScript> script = std::make_shared<CancelScript>();
        script->version = QByteArray::fromHex("6102030405060708090a0b0c");
        script->magic = QByteArray::fromHex("aabbeeff");
        script->answerSync.store(false, std::memory_order_release);
        script->answerFw.store(false, std::memory_order_release);

        std::shared_ptr<FakeSerialDevicePlan> plan = makeCancelPlan(script);
        OpenMVPluginSerialPort port(150, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        QString openError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &openError, 5000), qPrintable(openError));

        // Put the transport into syncRequired via a written command + empty timeout.
        const PortCommandResult timedOut = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);
        QVERIFY(timedOut.gotResult);
        QVERIFY(!timedOut.result.m_ok);
        QVERIFY(port.syncRecoveryRequired());

        const int openCountBefore = plan->openCount.load(std::memory_order_acquire);
        const int fwCountBefore = script->fwVersionCount.load(std::memory_order_acquire);
        int confirmCount = 0;
        QString confirmError;

        auto makeCallbacks = [&](bool confirmRecovery, bool failNextOpen) {
            OpenMVConnectOpenFlow::Callbacks callbacks;
            callbacks.isShuttingDown = []() { return false; };
            callbacks.isProgressCanceled = []() { return false; };
            callbacks.isNonRetryableError = [](const QString &) { return false; };
            callbacks.confirmLegacyRecovery = [&, confirmRecovery, failNextOpen](const QString &error) {
                ++confirmCount;
                confirmError = error;

                if(failNextOpen)
                {
                    plan->failOpen.store(true, std::memory_order_release);
                }

                return confirmRecovery;
            };
            return callbacks;
        };

        // Phase 0 fails with syncRequired; the operator declines recovery.
        {
            OpenMVConnectOpenFlow flow(&port, QStringLiteral("fake"), 2000, 3000, 3,
                                       QStringLiteral("Timed out while opening the serial port."));
            flow.setCallbacks(makeCallbacks(false, false));
            const OpenMVConnectOpenFlow::Result result = flow.run();

            QCOMPARE(result.outcome, OpenMVConnectOpenFlow::Outcome::CancelledByUser);
            QVERIFY2(result.error.contains(QStringLiteral("QUERY_STATUS")), qPrintable(result.error));
            QCOMPARE(confirmCount, 1);
            QVERIFY(confirmError.contains(QStringLiteral("QUERY_STATUS")));
            QVERIFY(plan->openCount.load(std::memory_order_acquire) > openCountBefore);
            QCOMPARE(script->fwVersionCount.load(std::memory_order_acquire), fwCountBefore);
        }

        // Operator confirms; phase 2's explicit open failure must surface.
        const int openCountBeforeSecondFlow = plan->openCount.load(std::memory_order_acquire);
        {
            OpenMVConnectOpenFlow flow(&port, QStringLiteral("fake"), 2000, 3000, 3,
                                       QStringLiteral("Timed out while opening the serial port."));
            flow.setCallbacks(makeCallbacks(true, true));
            const OpenMVConnectOpenFlow::Result result = flow.run();

            QCOMPARE(result.outcome, OpenMVConnectOpenFlow::Outcome::Failed);
            QCOMPARE(result.error, QStringLiteral("fake transport error"));
            QVERIFY(!result.error.isEmpty());
            QCOMPARE(confirmCount, 2);
            // Phase 0 opened once; phase 1 attempted to open again and failed.
            QVERIFY(plan->openCount.load(std::memory_order_acquire) >= openCountBeforeSecondFlow + 2);
            QCOMPARE(script->fwVersionCount.load(std::memory_order_acquire), fwCountBefore);
        }

        QVERIFY(port.shutdownThread(1000));
    }

    // N1 follow-up (issue 2a): an armed legacy recovery only authorizes trying
    // the old-firmware fallback; it must NOT turn a probe WRITE failure into a
    // successful open. The authorization is consumed and syncRequired remains.
    void armedLegacyRecoveryProbeWriteFailureDoesNotOpen()
    {
        std::shared_ptr<CancelScript> script = std::make_shared<CancelScript>();
        script->version = QByteArray::fromHex("7102030405060708090a0b0c");
        script->magic = QByteArray::fromHex("aabbeeff");
        script->answerSync.store(false, std::memory_order_release);
        script->answerFw.store(false, std::memory_order_release);

        std::shared_ptr<FakeSerialDevicePlan> plan = makeCancelPlan(script);
        OpenMVPluginSerialPort port(150, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        QString openError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &openError, 5000), qPrintable(openError));

        const PortCommandResult timedOut = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);
        QVERIFY(timedOut.gotResult);
        QVERIFY(!timedOut.result.m_ok);
        QVERIFY(port.syncRecoveryRequired());

        // Probe write fails: armed recovery must not open, and must be consumed.
        plan->failQueryStatusWrite.store(true, std::memory_order_release);
        QVERIFY(port.armLegacyRecoveryForUnverifiedSession(true));

        QString writeFailError;
        QVERIFY2(!openFakePort(port, QStringLiteral("fake"), &writeFailError, 6000),
                 "armed legacy recovery reported success after the QUERY_STATUS probe write failed");
        QVERIFY2(writeFailError.contains(QStringLiteral("probe failed")), qPrintable(writeFailError));
        QVERIFY2(writeFailError.contains(QStringLiteral("legacy recovery was not used")), qPrintable(writeFailError));
        QVERIFY2(writeFailError.contains(QStringLiteral("authorization was consumed")), qPrintable(writeFailError));
        QVERIFY(!port.lastOpenUsedLegacyRecovery());
        QVERIFY(port.syncRecoveryRequired());

        // Authorization was consumed: a plain open without re-arming fails and
        // runs the normal no-marker probe path (probe write now succeeds).
        plan->failQueryStatusWrite.store(false, std::memory_order_release);
        QString plainError;
        QVERIFY2(!openFakePort(port, QStringLiteral("fake"), &plainError, 6000),
                 "plain open after a failed armed probe was accepted without new authorization");
        QVERIFY2(plainError.contains(QStringLiteral("QUERY_STATUS")), qPrintable(plainError));
        QVERIFY(port.syncRecoveryRequired());

        // Explicit re-arming still allows the legacy fallback once the probe can
        // be written and no marker is observed.
        QVERIFY(port.armLegacyRecoveryForUnverifiedSession(true));
        QString legacyError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &legacyError, 6000), qPrintable(legacyError));
        QVERIFY(port.lastOpenUsedLegacyRecovery());
        QVERIFY(!port.syncRecoveryRequired());

        QVERIFY(port.shutdownThread(1000));
    }

    // N1 follow-up (issue 2b): cancellation during an armed probe is a hard
    // failure, not a legacy-recovery success. The authorization is consumed and
    // the cancel flag is cleared so a later open still runs the marker probe.
    void armedLegacyRecoveryCancelDuringProbeDoesNotOpen()
    {
        std::shared_ptr<CancelScript> script = std::make_shared<CancelScript>();
        script->version = QByteArray::fromHex("8102030405060708090a0b0c");
        script->magic = QByteArray::fromHex("aabbeeff");
        script->answerSync.store(false, std::memory_order_release);
        script->answerFw.store(false, std::memory_order_release);

        std::shared_ptr<FakeSerialDevicePlan> plan = makeCancelPlan(script);
        OpenMVPluginSerialPort port(150, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        QString openError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &openError, 5000), qPrintable(openError));

        const PortCommandResult timedOut = runPortCommand(
            port,
            OpenMVPluginSerialPortCommand(fwVersionRequest(), FW_VERSION_RESPONSE_LEN, 0, 0),
            3000);
        QVERIFY(timedOut.gotResult);
        QVERIFY(!timedOut.result.m_ok);
        QVERIFY(port.syncRecoveryRequired());

        QVERIFY(port.armLegacyRecoveryForUnverifiedSession(true));

        const int queriesBefore = script->queryStatusCount.load(std::memory_order_acquire);
        bool cancelSent = false;
        QTimer cancelPoll;
        cancelPoll.setInterval(10);
        const QMetaObject::Connection pollConn = connect(&cancelPoll, &QTimer::timeout, this, [&]() {
            if((!cancelSent) && (script->queryStatusCount.load(std::memory_order_acquire) > queriesBefore))
            {
                cancelSent = true;
                port.cancelCurrentCommand();
            }
        });
        cancelPoll.start();

        QString cancelError;
        const bool cancelOpenOk = openFakePort(port, QStringLiteral("fake"), &cancelError, 6000);

        cancelPoll.stop();
        disconnect(pollConn);

        QVERIFY(cancelSent);
        QVERIFY2(!cancelOpenOk, "armed legacy recovery reported success after the QUERY_STATUS probe was cancelled");
        QVERIFY2(cancelError.contains(QStringLiteral("cancelled"), Qt::CaseInsensitive), qPrintable(cancelError));
        QVERIFY2(cancelError.contains(QStringLiteral("legacy recovery was not used")), qPrintable(cancelError));
        QVERIFY2(cancelError.contains(QStringLiteral("authorization was consumed")), qPrintable(cancelError));
        QVERIFY(!port.lastOpenUsedLegacyRecovery());
        QVERIFY(port.syncRecoveryRequired());

        // Authorization consumed and cancel flag cleared: a plain open retries
        // the normal marker probe, observes no marker, and fails.
        const int queriesAfterCancel = script->queryStatusCount.load(std::memory_order_acquire);
        QString plainError;
        QVERIFY2(!openFakePort(port, QStringLiteral("fake"), &plainError, 6000),
                 "plain open after cancelled armed probe was accepted without new authorization");
        QVERIFY(script->queryStatusCount.load(std::memory_order_acquire) > queriesAfterCancel);
        QVERIFY2(plainError.contains(QStringLiteral("QUERY_STATUS")), qPrintable(plainError));
        QVERIFY(port.syncRecoveryRequired());

        // Explicit re-arming permits one unverified legacy session.
        QVERIFY(port.armLegacyRecoveryForUnverifiedSession(true));
        QString legacyError;
        QVERIFY2(openFakePort(port, QStringLiteral("fake"), &legacyError, 6000), qPrintable(legacyError));
        QVERIFY(port.lastOpenUsedLegacyRecovery());
        QVERIFY(!port.syncRecoveryRequired());

        QVERIFY(port.shutdownThread(1000));
    }

    // N1 follow-up (issue 3): the first open exceeds the wait budget and only
    // completes later with success. The flow must not retry while that open is
    // still in flight; it must accept only this request's late result, must not
    // report success before the open actually finished, and must leave no
    // queued reopen behind after handshaking could begin.
    void lateOpenSuccessAfterAttemptTimeoutDoesNotRetryOrReopen()
    {
        std::shared_ptr<FakeSerialDevicePlan> plan = std::make_shared<FakeSerialDevicePlan>();
        plan->openDelayMs = 350;

        std::atomic<int> writeCount{0};
        plan->onWrite = [&writeCount](const QByteArray &, FakeSerialDevice &) {
            writeCount.fetch_add(1, std::memory_order_acq_rel);
        };

        OpenMVPluginSerialPort port(-1, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        int confirmCount = 0;
        OpenMVConnectOpenFlow::Callbacks callbacks;
        callbacks.isShuttingDown = []() { return false; };
        callbacks.isProgressCanceled = []() { return false; };
        callbacks.isNonRetryableError = [](const QString &) { return false; };
        callbacks.confirmLegacyRecovery = [&confirmCount](const QString &) {
            ++confirmCount;
            return false;
        };

        OpenMVConnectOpenFlow flow(&port, QStringLiteral("fake"), 120, 3000, 3,
                                   QStringLiteral("Timed out while opening the serial port."), 2000);
        flow.setCallbacks(callbacks);

        QElapsedTimer elapsed;
        elapsed.start();
        const OpenMVConnectOpenFlow::Result result = flow.run();
        const qint64 flowMs = elapsed.elapsed();

        // The first (and only) open took ~350ms while the wait budget was 120ms.
        // Success must only be reported after that late result arrived.
        QCOMPARE(result.outcome, OpenMVConnectOpenFlow::Outcome::NormalOpen);
        QVERIFY(result.error.isEmpty());
        QVERIFY2(flowMs >= 320, qPrintable(QStringLiteral("flow returned at %1ms, before the delayed open completed").arg(flowMs)));
        QCOMPARE(confirmCount, 0);
        QCOMPARE(plan->openCount.load(std::memory_order_acquire), 1);
        QCOMPARE(writeCount.load(std::memory_order_acquire), 0);

        // Give any accidentally queued retry/reopen time to execute; none may.
        QTest::qWait(250);
        QCOMPARE(plan->openCount.load(std::memory_order_acquire), 1);
        QCOMPARE(writeCount.load(std::memory_order_acquire), 0);

        QVERIFY(port.shutdownThread(1000));
    }

    // N1 follow-up (issue 3): the first open exceeds the wait budget and later
    // reports failure. Retry is allowed only after that in-flight operation has
    // finished; the second (successful) open is a distinct request, and no
    // third queued open or premature handshake may occur.
    void lateOpenFailureRetriesOnlyAfterFirstCompletes()
    {
        std::shared_ptr<FakeSerialDevicePlan> plan = std::make_shared<FakeSerialDevicePlan>();
        plan->openDelayMs = 300;
        // One full production open attempt fails via its two transport-open
        // fallback calls; the next attempt's first transport open succeeds.
        plan->failNextOpenAttempts.store(2, std::memory_order_release);

        std::atomic<int> writeCount{0};
        plan->onWrite = [&writeCount](const QByteArray &, FakeSerialDevice &) {
            writeCount.fetch_add(1, std::memory_order_acq_rel);
        };

        OpenMVPluginSerialPort port(-1, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        OpenMVConnectOpenFlow::Callbacks callbacks;
        callbacks.isShuttingDown = []() { return false; };
        callbacks.isProgressCanceled = []() { return false; };
        callbacks.isNonRetryableError = [](const QString &) { return false; };
        callbacks.confirmLegacyRecovery = [](const QString &) { return false; };

        OpenMVConnectOpenFlow flow(&port, QStringLiteral("fake"), 120, 4000, 3,
                                   QStringLiteral("Timed out while opening the serial port."), 2000);
        flow.setCallbacks(callbacks);

        QElapsedTimer elapsed;
        elapsed.start();
        const OpenMVConnectOpenFlow::Result result = flow.run();
        const qint64 flowMs = elapsed.elapsed();

        // Attempt 1: two 300ms transport opens then failure (~600ms).
        // Attempt 2: one 300ms transport open then success (~900ms total).
        QCOMPARE(result.outcome, OpenMVConnectOpenFlow::Outcome::NormalOpen);
        QVERIFY(result.error.isEmpty());
        QVERIFY2(flowMs >= 850, qPrintable(QStringLiteral("flow returned at %1ms, before both sequential attempts completed").arg(flowMs)));
        QCOMPARE(plan->openCount.load(std::memory_order_acquire), 3);
        QCOMPARE(writeCount.load(std::memory_order_acquire), 0);

        QTest::qWait(250);
        QCOMPARE(plan->openCount.load(std::memory_order_acquire), 3);
        QCOMPARE(writeCount.load(std::memory_order_acquire), 0);

        QVERIFY(port.shutdownThread(1000));
    }

    // N1 follow-up (issue 3): an open that outlives the wait + settle window is
    // reported as failure WITHOUT queuing another open. A subsequent flow waits
    // for that in-flight operation before opening again, so the stale result
    // cannot be mistaken for the new request's result and nothing reopens the
    // port after the new session is established.
    void openBeyondSettleWindowFailsWithoutQueuingOrStaleReopen()
    {
        std::shared_ptr<FakeSerialDevicePlan> plan = std::make_shared<FakeSerialDevicePlan>();
        plan->openDelayMs = 600;

        std::atomic<int> writeCount{0};
        plan->onWrite = [&writeCount](const QByteArray &, FakeSerialDevice &) {
            writeCount.fetch_add(1, std::memory_order_acq_rel);
        };

        OpenMVPluginSerialPort port(-1, -1, Q_NULLPTR,
                                    [plan](const QString &name, QObject *parent) {
                                        return new FakeSerialDevice(plan, name, parent);
                                    });

        OpenMVConnectOpenFlow::Callbacks callbacks;
        callbacks.isShuttingDown = []() { return false; };
        callbacks.isProgressCanceled = []() { return false; };
        callbacks.isNonRetryableError = [](const QString &) { return false; };
        callbacks.confirmLegacyRecovery = [](const QString &) { return false; };

        // Flow 1: wait budget 100ms + settle 100ms < 600ms open time.
        {
            OpenMVConnectOpenFlow flow(&port, QStringLiteral("fake"), 100, 2000, 3,
                                       QStringLiteral("Timed out while opening the serial port."), 100);
            flow.setCallbacks(callbacks);
            const OpenMVConnectOpenFlow::Result result = flow.run();

            QCOMPARE(result.outcome, OpenMVConnectOpenFlow::Outcome::Failed);
            QVERIFY2(result.error.contains(QStringLiteral("still running")), qPrintable(result.error));
            QVERIFY2(result.error.contains(QStringLiteral("No new open was queued")), qPrintable(result.error));
            QCOMPARE(plan->openCount.load(std::memory_order_acquire), 1);
            QCOMPARE(writeCount.load(std::memory_order_acquire), 0);
            QVERIFY(port.isOpenInFlight());
        }

        // Flow 2 starts immediately while flow 1's open is still running.
        // It must wait for it to finish, then issue its own request; the stale
        // result (request 1) must not satisfy request 2, and no handshake happens
        // before request 2's own result. Total: ~400ms wait + 600ms open.
        {
            OpenMVConnectOpenFlow flow(&port, QStringLiteral("fake"), 2000, 3000, 3,
                                       QStringLiteral("Timed out while opening the serial port."), 2000);
            flow.setCallbacks(callbacks);
            QElapsedTimer elapsed;
            elapsed.start();
            const OpenMVConnectOpenFlow::Result result = flow.run();
            const qint64 flowMs = elapsed.elapsed();

            QCOMPARE(result.outcome, OpenMVConnectOpenFlow::Outcome::NormalOpen);
            QVERIFY(result.error.isEmpty());
            QVERIFY2(flowMs >= 850, qPrintable(QStringLiteral("second flow returned at %1ms, before waiting for the stale open and its own open").arg(flowMs)));
            QCOMPARE(plan->openCount.load(std::memory_order_acquire), 2);
            QCOMPARE(writeCount.load(std::memory_order_acquire), 0);
        }

        // No queued reopen may run after the second session is established.
        QTest::qWait(300);
        QCOMPARE(plan->openCount.load(std::memory_order_acquire), 2);
        QCOMPARE(writeCount.load(std::memory_order_acquire), 0);

        QVERIFY(port.shutdownThread(1000));
    }
};

QTEST_MAIN(TestOpenMVProduction)
#include "tst_openmv_production.moc"
