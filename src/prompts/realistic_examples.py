"""One-shot examples mirrored from the curated Calculator scenarios."""

# ============================================================================
# TYPESCRIPT REALISTIC EXAMPLE
# ============================================================================

TYPESCRIPT_REALISTIC_EXAMPLE = """
=== EXAMPLE GHERKIN FEATURE ===

// File: features/calculator.feature
```gherkin
Feature: Simple Calculator
  As a user
  I want to sum two numbers
  To get the correct result

  Scenario: Sum two numbers
    Given I have the numbers 5 and 3
    When I sum the numbers
    Then the result should be 8
```

=== EXAMPLE IMPLEMENTATION FILES ===

// File: src/calculator.ts
```typescript
class Calculator {
  private num1: number;
  private num2: number;

  constructor(num1: number, num2: number) {
    this.num1 = num1;
    this.num2 = num2;
  }

  sum(): number {
    return this.num1 + this.num2;
  }
}

export default Calculator;
```

=== EXAMPLE EXPECTED CUCUMBER STEP DEFINITIONS ===

// File:features/step_definitions/calculator.ts
```typescript
import { Given, When, Then } from '@cucumber/cucumber';
import Calculator from '../../src/calculator';

let calculator: Calculator;
let result: number;

Given('I have the numbers {int} and {int}', function(num1: number, num2: number) {
  calculator = new Calculator(num1, num2);
});

When('I sum the numbers', function() {
  result = calculator.sum();
});

Then('the result should be {int}', function(expected: number) {
  if (result !== expected) {
    throw new Error(`Expected ${expected} but got ${result}`);
  }
});
```
"""


# ============================================================================
# JAVASCRIPT REALISTIC EXAMPLE
# ============================================================================

JAVASCRIPT_REALISTIC_EXAMPLE = """
=== EXAMPLE GHERKIN FEATURE ===

// File: features/calculator.feature
```gherkin
Feature: Simple Calculator
  As a user
  I want to sum two numbers
  To get the correct result

  Scenario: Sum two numbers
    Given I have the numbers 5 and 3
    When I sum the numbers
    Then the result should be 8
```

=== EXAMPLE IMPLEMENTATION FILES ===

// File: src/calculator.js
```javascript
class Calculator {
  constructor(num1, num2) {
    this.num1 = num1;
    this.num2 = num2;
  }

  sum() {
    return this.num1 + this.num2;
  }
}

module.exports = Calculator;
```

=== EXAMPLE EXPECTED CUCUMBER STEP DEFINITIONS ===

// File: features/step_definitions/calculator.js
```javascript
const { Given, When, Then } = require('@cucumber/cucumber');
const Calculator = require('../../src/calculator');

let calculator;
let result;

Given('I have the numbers {int} and {int}', function(num1, num2) {
  calculator = new Calculator(num1, num2);
});

When('I sum the numbers', function() {
  result = calculator.sum();
});

Then('the result should be {int}', function(expected) {
  if (result !== expected) {
    throw new Error(`Expected ${expected} but got ${result}`);
  }
});
```
"""


# ============================================================================
# JAVA REALISTIC EXAMPLE
# ============================================================================

JAVA_REALISTIC_EXAMPLE = """
=== EXAMPLE GHERKIN FEATURE ===

// File: src/test/resources/features/calculator.feature
```gherkin
Feature: Simple Calculator
  As a user
  I want to sum two numbers
  To get the correct result

  Scenario: Sum two numbers
    Given I have the numbers 5 and 3
    When I sum the numbers
    Then the result should be 8
```

=== EXAMPLE IMPLEMENTATION FILES ===      

// File: src/main/java/com/calculator/Calculator.java
```java
package com.calculator;

public class Calculator {
    private int num1;
    private int num2;

    public Calculator(int num1, int num2) {
        this.num1 = num1;
        this.num2 = num2;
    }

    public int sum() {
        return num1 + num2;
    }
}
```

=== EXAMPLE EXPECTED CUCUMBER STEP DEFINITIONS ===

// File: src/test/java/CalculatorSteps.java
```java
import io.cucumber.java.en.Given;
import io.cucumber.java.en.When;
import io.cucumber.java.en.Then;
import com.calculator.Calculator;

public class CalculatorSteps {
    private Calculator calculator;
    private int result;

    @Given("I have the numbers {int} and {int}")
    public void i_have_the_numbers(int num1, int num2) {
        calculator = new Calculator(num1, num2);
    }

    @When("I sum the numbers")
    public void i_sum_the_numbers() {
        result = calculator.sum();
    }

    @Then("the result should be {int}")
    public void the_result_should_be(int expected) {
        if (result != expected) {
            throw new AssertionError("Expected " + expected + " but got " + result);
        }
    }
}
```
"""


# ============================================================================
# RUBY REALISTIC EXAMPLE
# ============================================================================

RUBY_REALISTIC_EXAMPLE = """
=== EXAMPLE GHERKIN FEATURE ===

// File: features/calculator.feature
```gherkin
Feature: Simple Calculator
  As a user
  I want to sum two numbers
  To get the correct result

  Scenario: Sum two numbers
    Given I have the numbers 5 and 3
    When I sum the numbers
    Then the result should be 8
```

=== EXAMPLE IMPLEMENTATION FILES ===      

// File: lib/calculator.rb
```ruby
class Calculator
  attr_reader :num1, :num2

  def initialize(num1, num2)
    @num1 = num1
    @num2 = num2
  end

  def sum
    @num1 + @num2
  end
end
```

=== EXAMPLE EXPECTED CUCUMBER STEP DEFINITIONS ===

// File: features/step_definitions/calculator_steps.rb
```ruby
# frozen_string_literal: true

calculator = nil
result = nil

Given('I have the numbers {int} and {int}') do |num1, num2|
  calculator = Calculator.new(num1, num2)
end

When('I sum the numbers') do
  result = calculator.sum
end

Then('the result should be {int}') do |expected|
  raise "Expected #{expected} but got #{result}" unless result == expected
end
```
"""
