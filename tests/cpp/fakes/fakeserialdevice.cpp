#include "fakeserialdevice.h"

namespace OpenMV {
namespace Internal {

FakeSerialDevice::FakeSerialDevice(std::shared_ptr<FakeSerialDevicePlan> plan, const QString &name, QObject *parent)
    : OpenMVPluginSerialPort_thing(name, parent), m_plan(std::move(plan)), m_name(name)
{
    m_clock.start();
}

FakeSerialDevice::~FakeSerialDevice()
{
    if(m_plan)
    {
        m_plan->destroyCount.fetch_add(1, std::memory_order_acq_rel);
    }
}

QString FakeSerialDevice::portName()
{
    return m_name;
}

void FakeSerialDevice::setReadBufferSize(qint64)
{
}

bool FakeSerialDevice::setBaudRate(qint32)
{
    return true;
}

bool FakeSerialDevice::open(QIODevice::OpenMode)
{
    if(m_plan)
    {
        m_plan->openCount.fetch_add(1, std::memory_order_acq_rel);

        if(m_plan->openDelayMs > 0)
        {
            // Deliberately not interruptible: models a driver/USB operation
            // that exceeds a shutdown budget while still executing plugin code.
            QThread::msleep(static_cast<unsigned long>(m_plan->openDelayMs));
        }

        if(m_plan->failOpen.load(std::memory_order_acquire))
        {
            return false;
        }

        int remainingFailures = m_plan->failNextOpenAttempts.load(std::memory_order_acquire);

        while(remainingFailures > 0)
        {
            if(m_plan->failNextOpenAttempts.compare_exchange_weak(remainingFailures, remainingFailures - 1,
                                                                   std::memory_order_acq_rel))
            {
                return false;
            }
        }

        return true;
    }

    return false;
}

bool FakeSerialDevice::flush()
{
    return true;
}

QString FakeSerialDevice::errorString()
{
    return QStringLiteral("fake transport error");
}

void FakeSerialDevice::clearError()
{
}

QByteArray FakeSerialDevice::readAll()
{
    collectDue();
    const QByteArray data = m_available;
    m_available.clear();
    return data;
}

qint64 FakeSerialDevice::write(const QByteArray &data)
{
    if(m_plan && m_plan->failQueryStatusWrite.load(std::memory_order_acquire)
       && (data.size() >= 2)
       && (static_cast<quint8>(data.at(0)) == __USBDBG_CMD)
       && (static_cast<quint8>(data.at(1)) == __USBDBG_QUERY_STATUS))
    {
        return -1;
    }

    if(m_plan && m_plan->onWrite)
    {
        m_plan->onWrite(data, *this);
    }

    return data.size();
}

qint64 FakeSerialDevice::bytesAvailable()
{
    collectDue();
    return m_available.size();
}

qint64 FakeSerialDevice::bytesToWrite()
{
    return 0;
}

bool FakeSerialDevice::waitForReadyRead(int msecs)
{
    collectDue();

    if(!m_available.isEmpty())
    {
        return true;
    }

    const qint64 deadline = m_clock.elapsed() + qMax(0, msecs);

    forever
    {
        collectDue();

        if(!m_available.isEmpty())
        {
            return true;
        }

        const qint64 now = m_clock.elapsed();

        if(now >= deadline)
        {
            return false;
        }

        if(m_pending.isEmpty())
        {
            QThread::msleep(static_cast<unsigned long>(qMin<qint64>(2, deadline - now)));
        }
        else
        {
            const qint64 waitMs = qMax<qint64>(1, qMin<qint64>(m_pending.first().dueMs - now, deadline - now));
            QThread::msleep(static_cast<unsigned long>(qMin<qint64>(2, waitMs)));
        }
    }
}

bool FakeSerialDevice::waitForBytesWritten(int)
{
    return true;
}

bool FakeSerialDevice::setDataTerminalReady(bool)
{
    return true;
}

bool FakeSerialDevice::setRequestToSend(bool)
{
    return true;
}

void FakeSerialDevice::scheduleBytes(const QByteArray &data, qint64 delayMs)
{
    if(data.isEmpty())
    {
        return;
    }

    const qint64 now = m_clock.elapsed();
    const qint64 due = qMax(now + qMax<qint64>(0, delayMs), lastDueMs());
    m_pending.append(PendingChunk{due, data});
}

void FakeSerialDevice::scheduleBytesAfterLast(const QByteArray &data, qint64 gapMs)
{
    if(data.isEmpty())
    {
        return;
    }

    const qint64 due = lastDueMs() + qMax<qint64>(0, gapMs);
    m_pending.append(PendingChunk{due, data});
}

qint64 FakeSerialDevice::nowMs() const
{
    return m_clock.elapsed();
}

qint64 FakeSerialDevice::lastScheduledDueMs() const
{
    return lastDueMs();
}

void FakeSerialDevice::collectDue()
{
    const qint64 now = m_clock.elapsed();

    while(!m_pending.isEmpty() && (m_pending.first().dueMs <= now))
    {
        m_available.append(m_pending.takeFirst().data);
    }
}

qint64 FakeSerialDevice::lastDueMs() const
{
    return m_pending.isEmpty() ? m_clock.elapsed() : m_pending.last().dueMs;
}

} // namespace Internal
} // namespace OpenMV
