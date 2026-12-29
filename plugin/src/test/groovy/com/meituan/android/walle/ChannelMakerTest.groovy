package com.meituan.android.walle

import groovy.mock.interceptor.StubFor
import org.gradle.api.GradleException
import org.gradle.testfixtures.ProjectBuilder
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class ChannelMakerTest {
    @Rule public TemporaryFolder folder = new TemporaryFolder()

    private ChannelMaker task
    private File input
    private File output

    @Before
    void setUp() {
        def project = ProjectBuilder.builder().withProjectDir(folder.root).build()
        def extension = project.extensions.create('walle', Extension, project)
        extension.apkFileNameFormat = 'app_${channel}.apk'
        task = project.tasks.create('assembleReleaseChannels', ChannelMaker)
        task.targetProject = project
        input = folder.newFile('app.apk')
        output = folder.newFolder('channels')
    }

    private void generateApk() {
        // Exercise copying and naming without requiring a signed APK.
        def writer = new StubFor(ChannelWriter)
        writer.demand.put { file, channel, extraInfo -> }
        writer.use {
            task.generateChannelApk(input, output, [:], 'fortest', null, null)
        }
    }

    @Test
    void replacesFormattedApkOnRepeatedBuilds() {
        ['first', 'second'].each { version ->
            input.text = version
            generateApk()
            assert new File(output, 'app_fortest.apk').text == version
            assert !new File(output, 'app-fortest.apk').exists()
        }
    }

    @Test(expected = GradleException)
    void rejectsDirectoryAtFormattedApkPath() {
        folder.newFolder('channels', 'app_fortest.apk')
        generateApk()
    }
}
