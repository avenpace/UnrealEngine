#if defined(__APPLE__)
#include "efkMat.Utils.h"
// CoreFoundation rather than Foundation: Foundation pulls in Carbon's own FVector, which collides with the engine's.
#include <CoreFoundation/CoreFoundation.h>

namespace EffekseerMaterial
{

static std::string Normalize(const std::string& v, CFStringNormalizationForm form)
{
	CFMutableStringRef text = CFStringCreateMutable(kCFAllocatorDefault, 0);
	CFStringAppendCString(text, v.c_str(), kCFStringEncodingUTF8);
	CFStringNormalize(text, form);
	const CFIndex size = CFStringGetMaximumSizeForEncoding(CFStringGetLength(text), kCFStringEncodingUTF8) + 1;
	std::string res(size, '\0');
	if (!CFStringGetCString(text, res.data(), size, kCFStringEncodingUTF8))
	{
		CFRelease(text);
		return v;
	}
	CFRelease(text);
	res.resize(strlen(res.c_str()));
	return res;
}

std::string NFCtoNFD(const std::string& v)
{
	return Normalize(v, kCFStringNormalizationFormD);
}

std::string NFDtoNFC(const std::string& v)
{
	return Normalize(v, kCFStringNormalizationFormC);
}

} // namespace EffekseerMaterial
#endif
