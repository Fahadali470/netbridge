package org.netbridge.app

import org.junit.Assert.assertEquals
import org.junit.Test

class BrandingTest {
    @Test
    fun taglineMatchesSpecification() {
        assertEquals("Your Devices. Your Network. Your Data. No Cloud Required.", Branding.TAGLINE)
    }
}
