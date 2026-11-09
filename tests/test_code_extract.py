import unittest

from src.utils.code_extract import extract_and_validate_code


class CodeExtractTests(unittest.TestCase):
    def test_ruby_todomvc_response_is_not_rejected_as_placeholder(self) -> None:
        response = """```ruby
Given(/^I am on "(.*)" page$/) do |page_name|
  visit_page(page_name)
end

Given(/^there are (\\d+) todo items$/) do |count|
  create_todo_items(count.to_i)
end

Given(/^I am working on first item in the list$/) do
  @first_item = find_first_todo_item
end

When(/^I double click on the item$/) do
  double_click(@first_item)
end

When(/^I clear the edit form for the item$/) do
  clear_edit_form(@first_item)
end

When(/^I enter "(.*)" in the edit form for the item$/) do |text|
  enter_text_in_edit_form(@first_item, text)
end

When(/^I click on the page footer$/) do
  click_on_page_footer
end

Then(/^I should see "(.*)" in the list$/) do |expected_text|
  list_items = get_todo_list_items
  raise "Expected to see '#{expected_text}' in the list, but it was not found." unless list_items.include?(expected_text)
end
```"""

        extracted = extract_and_validate_code(response, "ruby")

        self.assertIsNotNone(extracted)
        self.assertIn("todo items", response)
        self.assertIn('Given(/^there are (\\d+) todo items$/)', extracted)

    def test_real_todo_placeholder_is_still_blocked(self) -> None:
        response = """```ruby
Given('I am on the page') do
  # TODO: implement this step
end
```"""

        extracted = extract_and_validate_code(response, "ruby")

        self.assertIsNone(extracted)


if __name__ == "__main__":
    unittest.main()
