#ifndef OPENMV_TEST_HOSTOSINFO_H
#define OPENMV_TEST_HOSTOSINFO_H

#include <QtCore/qglobal.h>

// Minimal stand-in for Qt Creator's Utils::HostOsInfo used by the production
// OpenMV transport/IO translation units under test. Only the method actually
// referenced by those units is provided.
namespace Utils {

class HostOsInfo
{
public:
    static bool isMacHost()
    {
#ifdef Q_OS_MACOS
        return true;
#else
        return false;
#endif
    }
};

} // namespace Utils

#endif // OPENMV_TEST_HOSTOSINFO_H
