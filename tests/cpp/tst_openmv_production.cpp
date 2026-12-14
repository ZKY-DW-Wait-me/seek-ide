#include "fakes/fakeiotransport.h"

#include "openmvpluginio.h"

#include <QBuffer>
#include <QColor>
#include <QElapsedTimer>
#include <QImage>
#include <QPixmap>
#include <QSignalSpy>
#include <QTimer>
#include <QtTest>

#include <memory>

using namespace OpenMV::Internal;

namespace {

constexpr int kFrameWidth = 64;
constexpr int kFrameHeight = 64;

QByteArray makePng(QRgb color)
{
    QImage image(kFrameWidth, kFrameHeight, QImage::Format_RGB888);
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
};

QTEST_MAIN(TestOpenMVProduction)
#include "tst_openmv_production.moc"
