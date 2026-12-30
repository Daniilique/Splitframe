package dev.splitframe

import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.File

class LanguageTest {
    @Test fun tagsFromAndroidFindTheirRow() {
        for ((i, tag) in Language.TAGS.withIndex()) assertEquals(i, Language.indexOf(tag))
        assertEquals(Language.indexOf("de"), Language.indexOf("de-AT"))
        assertEquals(Language.indexOf("pt"), Language.indexOf("pt-BR"))
        assertEquals(Language.indexOf("es"), Language.indexOf("es-419"))
        assertEquals(0, Language.indexOf("pl"))
    }

    @Test fun everyTranslationIsInTheList() {
        val folders = File("src/main/res").list()!!.filter { it.startsWith("values-") && File("src/main/res/$it/strings.xml").exists() }
        val tags = folders.map { it.removePrefix("values-").replace("-r", "-") }.toSet()
        assertEquals(tags, Language.TAGS.drop(2).toSet())
    }
}
