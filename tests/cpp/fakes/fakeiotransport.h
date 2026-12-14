#ifndef OPENMV_TEST_FAKEIOTRANSPORT_H
#define OPENMV_TEST_FAKEIOTRANSPORT_H

#include "openmvpluginserialport.h"

#include <QObject>
#include <QTimer>

#include <functional>

namespace OpenMV {
namespace Internal {

// Signal-level fake of OpenMVPluginSerialPort: no worker thread and no device.
// The production OpenMVPluginIO is connected to this object and cannot tell it
// apart from the real wrapper at the QObject signal boundary.
class FakeIoTransport : public OpenMVPluginSerialPort
{
    Q_OBJECT

public:

    explicit FakeIoTransport(QObject *parent = Q_NULLPTR);

    void setCommandHandler(std::function<void(const OpenMVPluginSerialPortCommand &, FakeIoTransport &)> handler);

    // Emits the inherited commandResult signal asynchronously (queued through
    // the event loop), matching the cross-thread delivery of the real transport.
    void respond(const OpenMVPluginSerialPortCommandResult &result, int delayMs = 0);

    void cancelCurrentCommand() override;

    int cancelCount = 0;

private slots:

    void handleCommand(const OpenMVPluginSerialPortCommand &command);

private:

    std::function<void(const OpenMVPluginSerialPortCommand &, FakeIoTransport &)> m_handler;
};

} // namespace Internal
} // namespace OpenMV

#endif // OPENMV_TEST_FAKEIOTRANSPORT_H
