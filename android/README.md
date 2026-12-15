# NetBridge Android app

Status: project skeleton only. **It has never been built** (the authoring environment has no Android SDK or Gradle),
so versions in `gradle/libs.versions.toml` may need adjusting on the first build. See
[docs/DEVELOPER_GUIDE.md](../docs/DEVELOPER_GUIDE.md#android-environment) for setup.

Stack: Kotlin, Jetpack Compose, Gradle (AGP 8.13.2, Gradle 8.13, JDK 17), minSdk 29.
The Gradle wrapper script and jar are not included; create them once with `gradle wrapper --gradle-version 8.13`
or let Android Studio generate them.
