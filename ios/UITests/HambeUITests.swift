import XCTest

final class HambeUITests: XCTestCase {
    let app = XCUIApplication()

    func shot(_ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot())
        a.name = name
        a.lifetime = .keepAlways
        add(a)
    }

    func test1Pairing() {
        continueAfterFailure = false
        app.launchEnvironment = ["HAMBE_ADDRESS": "http://localhost:8787"]
        app.launch()
        let code = app.textFields["code"]
        XCTAssert(code.waitForExistence(timeout: 20))
        code.tap()
        code.typeText("WRONG")
        app.buttons["Pair this phone"].tap()
        XCTAssert(app.staticTexts["Wrong code"].waitForExistence(timeout: 10))
        shot("1-pair")
        code.tap()
        code.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 5) + "ABCD-EFGH")
        app.buttons["Pair this phone"].tap()
        XCTAssert(app.staticTexts["Fix the calculator"].waitForExistence(timeout: 10))
    }

    func test2Thread() {
        continueAfterFailure = false
        app.launchEnvironment = ["HAMBE_ADDRESS": "http://localhost:8787", "HAMBE_TOKEN": "test"]
        app.launch()
        let row = app.staticTexts["Fix the calculator"]
        XCTAssert(row.waitForExistence(timeout: 20))
        XCTAssert(app.staticTexts["first-project"].exists)
        shot("2-projects")
        row.tap()
        let yes = app.buttons["Yes"]
        XCTAssert(yes.waitForExistence(timeout: 10))
        shot("3-question")
        yes.tap()
        XCTAssert(app.staticTexts["The check passes."].waitForExistence(timeout: 10))
        XCTAssertFalse(yes.exists)
        shot("4-done")
        let box = app.descendants(matching: .any)["message"].firstMatch
        box.tap()
        box.typeText("thanks + more")
        app.buttons["Send"].tap()
        XCTAssert(app.staticTexts["You said: thanks + more"].waitForExistence(timeout: 10))
        app.navigationBars.buttons.element(boundBy: 0).tap()
        app.buttons["New thread"].tap()
        let prompt = app.descendants(matching: .any)["prompt"].firstMatch
        XCTAssert(prompt.waitForExistence(timeout: 10))
        prompt.typeText("Make a drum loop")
        shot("5-new")
        app.buttons["Start"].tap()
        XCTAssert(app.descendants(matching: .any)["message"].firstMatch.waitForExistence(timeout: 10))
    }

    func test4Chats() {
        continueAfterFailure = false
        app.launchEnvironment = ["HAMBE_ADDRESS": "http://localhost:8787", "HAMBE_TOKEN": "test"]
        app.launch()
        XCTAssert(app.staticTexts["Fix the calculator"].waitForExistence(timeout: 20))
        XCTAssertFalse(app.staticTexts["Best monsoon treks"].exists)
        app.buttons["Chats"].tap()
        XCTAssert(app.staticTexts["Best monsoon treks"].waitForExistence(timeout: 10))
        XCTAssertFalse(app.staticTexts["Fix the calculator"].exists)
        shot("8-chats")
        app.buttons["New chat"].tap()
        XCTAssert(app.descendants(matching: .any)["prompt"].firstMatch.waitForExistence(timeout: 10))
        XCTAssertFalse(app.switches.firstMatch.exists)
        shot("9-new-chat")
        app.buttons["Cancel"].tap()
        app.buttons["Projects"].tap()
        XCTAssert(app.staticTexts["Fix the calculator"].waitForExistence(timeout: 10))
    }

    func test3Dark() {
        continueAfterFailure = false
        app.launchEnvironment = ["HAMBE_ADDRESS": "http://localhost:8787", "HAMBE_TOKEN": "test", "HAMBE_DARK": "1"]
        app.launch()
        let row = app.staticTexts["Fix the calculator"]
        XCTAssert(row.waitForExistence(timeout: 20))
        shot("6-dark-projects")
        row.tap()
        XCTAssert(app.descendants(matching: .any)["message"].firstMatch.waitForExistence(timeout: 10))
        XCTAssert(app.staticTexts["The check passes."].waitForExistence(timeout: 10))
        shot("7-dark-thread")
    }
}
