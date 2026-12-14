#include "fakeiotransport.h"

namespace OpenMV {
namespace Internal {

FakeIoTransport::FakeIoTransport(QObject *parent) : OpenMVPluginSerialPort(InertTransportTag(), parent)
{
    connect(this, &OpenMVPluginSerialPort::command,
            this, &FakeIoTransport::handleCommand);
}

void FakeIoTransport::setCommandHandler(std::function<void(const OpenMVPluginSerialPortCommand &, FakeIoTransport &)> handler)
{
    m_handler = std::move(handler);
}

void FakeIoTransport::respond(const OpenMVPluginSerialPortCommandResult &result, int delayMs)
{
    QTimer::singleShot(qMax(0, delayMs), this, [this, result] {
        emit commandResult(result);
    });
}

void FakeIoTransport::cancelCurrentCommand()
{
    ++cancelCount;
}

void FakeIoTransport::handleCommand(const OpenMVPluginSerialPortCommand &command)
{
    if(m_handler)
    {
        m_handler(command, *this);
        return;
    }

    respond(OpenMVPluginSerialPortCommandResult(false, QByteArray(), OpenMVPluginSerialPortResultStatus::Disconnected));
}

} // namespace Internal
} // namespace OpenMV
